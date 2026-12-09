#include "paged_index.hpp"

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <new>
#include <mutex>
#include <shared_mutex>
#include <stdexcept>
#include <sstream>
#include <string>
#include <vector>

namespace pi {

Key test_value(Key key) {
    // Deterministic, injective-ish mix used by the acceptance harness.
    Key x = key * 0x9E3779B97F4A7C15ULL;
    x ^= x >> 30;
    x *= 0xBF58476D1CE4E5B9ULL;
    x ^= x >> 27;
    x *= 0x94D049BB133111EBULL;
    x ^= x >> 31;
    return x;
}

namespace {

constexpr std::uint32_t INVALID_ID = UINT32_MAX;
constexpr std::uint8_t KIND_LEAF = 1;
constexpr std::uint8_t KIND_INTERNAL = 2;

// Every page starts with this 16-byte header; page arrays begin at offset 16,
// which keeps all uint64 arrays naturally aligned.
struct PageHeader {
    std::uint32_t id;        // id inside the kind-specific frame pool
    std::uint16_t count;     // leaf: KV count; internal: separator count
    std::uint8_t kind;       // KIND_LEAF / KIND_INTERNAL
    std::uint8_t child_kind; // internal only: kind of all child pages
    std::uint32_t next;      // leaf chain successor (leaf only)
    std::uint32_t prev;      // leaf chain predecessor (leaf only)
};

static_assert(sizeof(PageHeader) == 16, "page header must stay 16 bytes");

std::size_t align_up(std::size_t x, std::size_t a) { return (x + a - 1) & ~(a - 1); }

// Fixed-size frame pool backed by large slabs. Frames are never returned to
// the OS until the index is destroyed; released ids are reused, so the slab
// high-water mark equals the peak number of live pages (plus rounding).
class FramePool {
public:
    FramePool(std::size_t frame_bytes, std::uint32_t slots_per_slab)
        : frame_bytes_(frame_bytes),
          slots_(slots_per_slab == 0 ? 1 : slots_per_slab),
          slab_bytes_(frame_bytes * slots_) {}

    PageHeader* alloc() {
        std::uint32_t id;
        if (!free_ids_.empty()) {
            id = free_ids_.back();
            free_ids_.pop_back();
        } else {
            id = next_id_++;
            const std::size_t slab = id / slots_;
            if (slab == slabs_.size()) {
                slabs_.emplace_back(new unsigned char[slab_bytes_]);
            }
        }
        PageHeader* p = frame(id);
        p->id = id;
        return p;
    }

    void release(std::uint32_t id) { free_ids_.push_back(id); }

    PageHeader* frame(std::uint32_t id) {
        return reinterpret_cast<PageHeader*>(
            slabs_[id / slots_].get() +
            static_cast<std::size_t>(id % slots_) * frame_bytes_);
    }

    const PageHeader* frame(std::uint32_t id) const {
        return reinterpret_cast<const PageHeader*>(
            slabs_[id / slots_].get() +
            static_cast<std::size_t>(id % slots_) * frame_bytes_);
    }

    std::size_t slab_bytes() const { return slabs_.size() * slab_bytes_; }
    std::size_t account_bytes() const {
        return slab_bytes() +
               slabs_.capacity() * sizeof(void*) +
               free_ids_.capacity() * sizeof(std::uint32_t);
    }
    std::uint32_t id_high_water() const { return next_id_; }

private:
    std::size_t frame_bytes_;
    std::uint32_t slots_;
    std::size_t slab_bytes_;
    std::vector<std::unique_ptr<unsigned char[]>> slabs_;
    std::vector<std::uint32_t> free_ids_;
    std::uint32_t next_id_ = 0;
};

struct Frame {
    std::uint32_t page;   // internal page id
    std::uint32_t child;   // chosen child slot in that page
};

Entry* leaf_entries(PageHeader* p) {
    return reinterpret_cast<Entry*>(reinterpret_cast<unsigned char*>(p) +
                                   sizeof(PageHeader));
}

const Entry* leaf_entries(const PageHeader* p) {
    return reinterpret_cast<const Entry*>(
        reinterpret_cast<const unsigned char*>(p) + sizeof(PageHeader));
}

Key* internal_seps(PageHeader* p) {
    return reinterpret_cast<Key*>(reinterpret_cast<unsigned char*>(p) +
                                  sizeof(PageHeader));
}

const Key* internal_seps(const PageHeader* p) {
    return reinterpret_cast<const Key*>(
        reinterpret_cast<const unsigned char*>(p) + sizeof(PageHeader));
}

std::uint32_t* internal_children(PageHeader* p, std::uint32_t capacity) {
    return reinterpret_cast<std::uint32_t*>(
        reinterpret_cast<unsigned char*>(p) + sizeof(PageHeader) +
        static_cast<std::size_t>(capacity) * sizeof(Key));
}

const std::uint32_t* internal_children(const PageHeader* p,
                                      std::uint32_t capacity) {
    return reinterpret_cast<const std::uint32_t*>(
        reinterpret_cast<const unsigned char*>(p) + sizeof(PageHeader) +
        static_cast<std::size_t>(capacity) * sizeof(Key));
}

}  // namespace

struct PagedIndex::Impl {
    const std::uint32_t C;  // page capacity (leaf entries / internal seps)
    const std::uint32_t leaf_min;
    const std::uint32_t int_min;
    const std::size_t leaf_frame_bytes;
    const std::size_t int_frame_bytes;

    mutable std::shared_mutex mu;

    FramePool leaf_pool;
    FramePool int_pool;

    std::uint8_t root_kind = KIND_LEAF;
    std::uint32_t root_id = 0;

    std::uint64_t live_entries = 0;
    std::uint64_t live_leaf_pages = 0;
    std::uint64_t live_internal_pages = 0;

    std::uint64_t peak_index_bytes = 0;
    std::uint64_t peak_net_bytes = 0;
    std::uint64_t max_ratio_q1000 = 0;  // max index*1000/net at size>=1024

    explicit Impl(Config cfg)
        : C(cfg.page_capacity),
          leaf_min((C + 1) / 2),
          int_min(C / 2),
          leaf_frame_bytes(sizeof(PageHeader) +
                           static_cast<std::size_t>(C) * sizeof(Entry)),
          int_frame_bytes(align_up(
              sizeof(PageHeader) + static_cast<std::size_t>(C) * sizeof(Key) +
                  static_cast<std::size_t>(C + 1) * sizeof(std::uint32_t),
              8)),
          leaf_pool(leaf_frame_bytes, cfg.frames_per_slab),
          int_pool(int_frame_bytes, cfg.frames_per_slab) {
        if (C < 2) {
            throw std::invalid_argument("page_capacity must be >= 2");
        }
        PageHeader* root = alloc_leaf();
        root_kind = KIND_LEAF;
        root_id = root->id;
        account_locked();
    }

    PageHeader* get_page(std::uint8_t kind, std::uint32_t id) {
        return kind == KIND_LEAF ? leaf_pool.frame(id) : int_pool.frame(id);
    }

    const PageHeader* get_page(std::uint8_t kind, std::uint32_t id) const {
        return kind == KIND_LEAF ? leaf_pool.frame(id) : int_pool.frame(id);
    }

    PageHeader* root() { return get_page(root_kind, root_id); }
    const PageHeader* root() const { return get_page(root_kind, root_id); }

    PageHeader* alloc_leaf() {
        PageHeader* p = leaf_pool.alloc();
        // FramePool::alloc() initializes p->id; all other header fields are
        // set explicitly below (the frame may be a reused slot).
        p->kind = KIND_LEAF;
        p->count = 0;
        p->child_kind = 0;
        p->next = INVALID_ID;
        p->prev = INVALID_ID;
        ++live_leaf_pages;
        return p;
    }

    PageHeader* alloc_internal(std::uint8_t child_kind) {
        PageHeader* p = int_pool.alloc();
        p->kind = KIND_INTERNAL;
        p->count = 0;
        p->child_kind = child_kind;
        p->next = INVALID_ID;
        p->prev = INVALID_ID;
        ++live_internal_pages;
        return p;
    }

    void release_page(PageHeader* p) {
        if (p->kind == KIND_LEAF) {
            leaf_pool.release(p->id);
            --live_leaf_pages;
        } else {
            int_pool.release(p->id);
            --live_internal_pages;
        }
    }

    std::uint64_t index_bytes_locked() const {
        return static_cast<std::uint64_t>(leaf_pool.account_bytes() +
                                          int_pool.account_bytes() +
                                          sizeof(*this));
    }

    void account_locked() {
        const std::uint64_t idx = index_bytes_locked();
        const std::uint64_t net = live_entries * sizeof(Entry);
        if (idx > peak_index_bytes) peak_index_bytes = idx;
        if (net > peak_net_bytes) peak_net_bytes = net;
        if (live_entries >= 1024) {
            const std::uint64_t q = idx * 1000ULL / net;
            if (q > max_ratio_q1000) max_ratio_q1000 = q;
        }
    }

    // ---- search / mutation -------------------------------------------

    bool put_locked(Key key, Value value) {
        for (;;) {
            std::vector<Frame> path;
            path.reserve(16);
            PageHeader* p = root();
            while (p->kind == KIND_INTERNAL) {
                const Key* seps = internal_seps(p);
                const std::uint32_t n = p->count;
                const std::uint32_t ci =
                    static_cast<std::uint32_t>(
                        std::upper_bound(seps, seps + n, key) - seps);
                path.push_back(Frame{p->id, ci});
                p = get_page(p->child_kind, internal_children(p, C)[ci]);
            }

            Entry* entries = leaf_entries(p);
            const std::uint32_t n = p->count;
            const std::int64_t pos64 =
                std::lower_bound(entries, entries + n, key,
                                 [](const Entry& e, Key k) { return e.key < k; }) -
                entries;
            const std::uint32_t pos = static_cast<std::uint32_t>(pos64);
            if (pos < n && entries[pos].key == key) {
                entries[pos].value = value;  // update, no structural change
                return false;
            }

            if (n < C) {
                std::memmove(entries + pos + 1, entries + pos,
                             static_cast<std::size_t>(n - pos) * sizeof(Entry));
                entries[pos] = Entry{key, value};
                p->count = static_cast<std::uint16_t>(n + 1);
                ++live_entries;
                account_locked();
                return true;
            }

            // Full leaf: fold the new entry into a sorted temporary and split.
            std::vector<Entry> tmp;
            tmp.reserve(C + 1);
            tmp.insert(tmp.end(), entries, entries + n);
            tmp.insert(tmp.begin() + pos, Entry{key, value});

            const std::uint32_t left_n = (C + 1) / 2;
            const std::uint32_t right_n = static_cast<std::uint32_t>(tmp.size()) - left_n;

            PageHeader* right = alloc_leaf();
            Entry* right_entries = leaf_entries(right);
            std::memcpy(entries, tmp.data(),
                        static_cast<std::size_t>(left_n) * sizeof(Entry));
            std::memcpy(right_entries, tmp.data() + left_n,
                        static_cast<std::size_t>(right_n) * sizeof(Entry));
            p->count = static_cast<std::uint16_t>(left_n);
            right->count = static_cast<std::uint16_t>(right_n);

            right->prev = p->id;
            right->next = p->next;
            if (p->next != INVALID_ID) {
                leaf_pool.frame(p->next)->prev = right->id;
            }
            p->next = right->id;

            ++live_entries;  // the new entry only; split rearranges existing
            account_locked();

            const Key promoted = right_entries[0].key;
            if (path.empty()) {
                PageHeader* new_root = alloc_internal(KIND_LEAF);
                new_root->count = 1;
                internal_seps(new_root)[0] = promoted;
                std::uint32_t* kids = internal_children(new_root, C);
                kids[0] = p->id;
                kids[1] = right->id;
                root_kind = KIND_INTERNAL;
                root_id = new_root->id;
            } else {
                const Frame f = path.back();
                insert_into_internal(f.page, f.child, promoted, right->id,
                                     path, static_cast<int>(path.size()) - 2);
            }
            return true;
        }
    }

    bool get_locked(Key key, Value* out) const {
        const PageHeader* p = root();
        while (p->kind == KIND_INTERNAL) {
            const Key* seps = internal_seps(p);
            const std::uint32_t ci = static_cast<std::uint32_t>(
                std::upper_bound(seps, seps + p->count, key) - seps);
            p = get_page(p->child_kind, internal_children(p, C)[ci]);
        }
        const Entry* entries = leaf_entries(p);
        const std::uint32_t n = p->count;
        const auto it = std::lower_bound(
            entries, entries + n, key,
            [](const Entry& e, Key k) { return e.key < k; });
        if (it != entries + n && it->key == key) {
            if (out != nullptr) *out = it->value;
            return true;
        }
        return false;
    }

    bool erase_locked(Key key) {
        std::vector<Frame> path;
        path.reserve(16);
        PageHeader* p = root();
        while (p->kind == KIND_INTERNAL) {
            const Key* seps = internal_seps(p);
            const std::uint32_t ci = static_cast<std::uint32_t>(
                std::upper_bound(seps, seps + p->count, key) - seps);
            path.push_back(Frame{p->id, ci});
            p = get_page(p->child_kind, internal_children(p, C)[ci]);
        }

        Entry* entries = leaf_entries(p);
        const std::uint32_t n = p->count;
        const auto it = std::lower_bound(
            entries, entries + n, key,
            [](const Entry& e, Key k) { return e.key < k; });
        if (it == entries + n || it->key != key) return false;

        const std::uint32_t pos = static_cast<std::uint32_t>(it - entries);
        std::memmove(entries + pos, entries + pos + 1,
                     static_cast<std::size_t>(n - pos - 1) * sizeof(Entry));
        p->count = static_cast<std::uint16_t>(n - 1);
        --live_entries;
        account_locked();

        // If the deleted entry was the leaf's minimum and the leaf still has
        // entries, refresh the page-summary separators that route to this
        // subtree. Only first-child slots propagate the subtree minimum.
        if (pos == 0 && p->count > 0) {
            refresh_leftmost_min(path, leaf_entries(p)[0].key);
        }

        if (p->id == root_id && root_kind == KIND_LEAF) {
            // Tree height is one: the root leaf is the only live page. When it
            // becomes empty the index is back to its canonical empty state.
            return true;
        }
        rebalance_leaf(p->id, path);
        return true;
    }

    void refresh_leftmost_min(const std::vector<Frame>& path, Key new_min) {
        if (path.empty()) return;  // The root itself is the leaf page.
        int d = static_cast<int>(path.size()) - 1;
        const Frame leaf_parent = path[static_cast<std::size_t>(d)];
        PageHeader* parent = int_pool.frame(leaf_parent.page);
        if (leaf_parent.child > 0) {
            internal_seps(parent)[leaf_parent.child - 1] = new_min;
            return;
        }
        // The leaf is its parent's first child: propagate the new subtree min
        // up through consecutive first-child slots.
        while (d > 0) {
            const Frame pf = path[static_cast<std::size_t>(d - 1)];
            PageHeader* gp = int_pool.frame(pf.page);
            if (pf.child > 0) {
                internal_seps(gp)[pf.child - 1] = new_min;
                return;
            }
            --d;
        }
    }

    // Insert separator `key` and child `new_child` into internal page `node_id`
    // at child slot `child_index` (the new separator occupies that index).
    // A roomy node is updated in place; a full node is split from temporary
    // C+1 / C+2 sequences so no shift can run past the fixed slot arrays.
    void insert_into_internal(std::uint32_t node_id, std::uint32_t child_index,
                               Key key, std::uint32_t new_child,
                               const std::vector<Frame>& path,
                               int parent_frame_pos) {
        PageHeader* node = int_pool.frame(node_id);
        const std::uint16_t n = node->count;

        if (n < C) {
            Key* seps = internal_seps(node);
            std::uint32_t* kids = internal_children(node, C);
            std::memmove(seps + child_index + 1, seps + child_index,
                         static_cast<std::size_t>(n - child_index) * sizeof(Key));
            std::memmove(kids + child_index + 2, kids + child_index + 1,
                         static_cast<std::size_t>(n - child_index) *
                             sizeof(std::uint32_t));
            seps[child_index] = key;
            kids[child_index + 1] = new_child;
            node->count = static_cast<std::uint16_t>(n + 1);
            account_locked();
            return;
        }

        // Full node: materialize the logical overflowed sequences.
        std::vector<Key> seq_seps;
        std::vector<std::uint32_t> seq_kids;
        seq_seps.reserve(C + 1);
        seq_kids.reserve(C + 2);
        const Key* old_seps = internal_seps(node);
        const std::uint32_t* old_kids = internal_children(node, C);
        for (std::uint32_t i = 0; i < n; ++i) {
            if (i == child_index) seq_seps.push_back(key);
            seq_seps.push_back(old_seps[i]);
        }
        if (child_index == n) seq_seps.push_back(key);
        for (std::uint32_t i = 0; i <= n; ++i) {
            seq_kids.push_back(old_kids[i]);
            if (i == child_index) seq_kids.push_back(new_child);
        }

        const std::uint32_t mid = (C + 1) / 2;  // promoted separator slot
        const Key promoted = seq_seps[mid];

        PageHeader* right = alloc_internal(node->child_kind);
        Key* left_seps = internal_seps(node);
        std::uint32_t* left_kids = internal_children(node, C);
        Key* right_seps = internal_seps(right);
        std::uint32_t* right_kids = internal_children(right, C);

        std::memcpy(left_seps, seq_seps.data(),
                    static_cast<std::size_t>(mid) * sizeof(Key));
        std::memcpy(left_kids, seq_kids.data(),
                    static_cast<std::size_t>(mid + 1) * sizeof(std::uint32_t));
        node->count = static_cast<std::uint16_t>(mid);

        const std::uint32_t right_sep_n = C - mid;
        const std::uint32_t right_child_n = C + 1 - mid;
        std::memcpy(right_seps, seq_seps.data() + mid + 1,
                    static_cast<std::size_t>(right_sep_n) * sizeof(Key));
        std::memcpy(right_kids, seq_kids.data() + mid + 1,
                    static_cast<std::size_t>(right_child_n) *
                        sizeof(std::uint32_t));
        right->count = static_cast<std::uint16_t>(right_sep_n);
        account_locked();

        propagate_promoted(node, right, promoted, path, parent_frame_pos);
    }

    void propagate_promoted(PageHeader* left_node, PageHeader* right_node,
                            Key promoted, const std::vector<Frame>& path,
                            int parent_frame_pos) {
        if (parent_frame_pos < 0) {
            PageHeader* new_root = alloc_internal(KIND_INTERNAL);
            new_root->count = 1;
            internal_seps(new_root)[0] = promoted;
            std::uint32_t* kids = internal_children(new_root, C);
            kids[0] = left_node->id;
            kids[1] = right_node->id;
            root_kind = KIND_INTERNAL;
            root_id = new_root->id;
        } else {
            const Frame& pf = path[static_cast<std::size_t>(parent_frame_pos)];
            insert_into_internal(pf.page, pf.child, promoted, right_node->id,
                                 path, parent_frame_pos - 1);
        }
    }

    // Remove separator at sep_index and its right child at child_index
    // (always sep_index + 1) from an internal page.
    void remove_internal_entry(PageHeader* p, std::uint32_t sep_index,
                               std::uint32_t child_index) {
        Key* seps = internal_seps(p);
        std::uint32_t* kids = internal_children(p, C);
        const std::uint16_t n = p->count;
        std::memmove(seps + sep_index, seps + sep_index + 1,
                     static_cast<std::size_t>(n - 1 - sep_index) * sizeof(Key));
        std::memmove(kids + child_index, kids + child_index + 1,
                     static_cast<std::size_t>(n - child_index) *
                         sizeof(std::uint32_t));
        p->count = static_cast<std::uint16_t>(n - 1);
        account_locked();
    }

    void collapse_root(PageHeader* root_node) {
        // Root internal has lost its last separator: keep its sole child.
        const std::uint32_t sole = internal_children(root_node, C)[0];
        const std::uint8_t child_kind = root_node->child_kind;
        release_page(root_node);
        root_kind = child_kind;
        root_id = sole;
        account_locked();
    }

    void rebalance_leaf(std::uint32_t leaf_id,
                        const std::vector<Frame>& path) {
        const Frame f = path.back();
        const std::uint32_t parent_id = f.page;
        const std::uint32_t ci = f.child;
        PageHeader* leaf = leaf_pool.frame(leaf_id);

        if (leaf->count >= leaf_min) return;

        PageHeader* parent = int_pool.frame(parent_id);
        std::uint32_t* pc = internal_children(parent, C);

        const bool take_left = ci > 0;
        const std::uint32_t sib_id = take_left ? pc[ci - 1] : pc[ci + 1];
        PageHeader* sib = leaf_pool.frame(sib_id);

        if (sib->count > leaf_min) {
            if (take_left) {
                // Borrow the largest entry of the left sibling.
                Entry* se = leaf_entries(sib);
                Entry* le = leaf_entries(leaf);
                const Entry moved = se[sib->count - 1];
                std::memmove(le + 1, le,
                             static_cast<std::size_t>(leaf->count) *
                                 sizeof(Entry));
                le[0] = moved;
                --sib->count;
                ++leaf->count;
                internal_seps(parent)[ci - 1] = le[0].key;
            } else {
                // Borrow the smallest entry of the right sibling.
                Entry* se = leaf_entries(sib);
                Entry* le = leaf_entries(leaf);
                const Entry moved = se[0];
                le[leaf->count] = moved;
                std::memmove(se, se + 1,
                             static_cast<std::size_t>(sib->count - 1) *
                                 sizeof(Entry));
                ++leaf->count;
                --sib->count;
                internal_seps(parent)[ci] = se[0].key;
            }
            // The borrow may change the modified leaf's minimum (notably when
            // an empty leftmost leaf is repopulated from its right sibling).
            // Refresh the ancestor summary chain so page summaries stay exact.
            refresh_leftmost_min(path, leaf_entries(leaf)[0].key);
            account_locked();
            return;
        }

        // Sibling cannot lend: merge the two leaves.
        std::uint32_t removed_child_index;
        std::uint32_t removed_sep_index;
        if (take_left) {
            Entry* se = leaf_entries(sib);
            Entry* le = leaf_entries(leaf);
            std::memcpy(se + sib->count, le,
                        static_cast<std::size_t>(leaf->count) * sizeof(Entry));
            sib->count = static_cast<std::uint16_t>(sib->count + leaf->count);
            sib->next = leaf->next;
            if (leaf->next != INVALID_ID) leaf_pool.frame(leaf->next)->prev = sib->id;
            removed_sep_index = ci - 1;
            removed_child_index = ci;
            release_page(leaf);
        } else {
            Entry* le = leaf_entries(leaf);
            Entry* se = leaf_entries(sib);
            std::memcpy(le + leaf->count, se,
                        static_cast<std::size_t>(sib->count) * sizeof(Entry));
            leaf->count = static_cast<std::uint16_t>(leaf->count + sib->count);
            leaf->next = sib->next;
            if (sib->next != INVALID_ID) leaf_pool.frame(sib->next)->prev = leaf->id;
            removed_sep_index = ci;
            removed_child_index = ci + 1;
            release_page(sib);
        }
        remove_internal_entry(parent, removed_sep_index, removed_child_index);
        propagate_internal_rebalance(parent_id, path,
                                    static_cast<int>(path.size()) - 1);
    }

    // After a child merge removed a separator from `node` (the page at
    // path[frame_idx].page), rebalance internal nodes upward as needed.
    void propagate_internal_rebalance(std::uint32_t node_id,
                                      const std::vector<Frame>& path,
                                      int frame_idx) {
        std::uint32_t cur = node_id;
        int d = frame_idx;
        for (;;) {
            PageHeader* node = int_pool.frame(cur);
            if (cur == root_id && root_kind == KIND_INTERNAL) {
                if (node->count == 0) collapse_root(node);
                return;
            }
            if (d <= 0) return;  // defensive: root should have been caught

            const Frame pf = path[static_cast<std::size_t>(d - 1)];
            const std::uint32_t gp_id = pf.page;
            const std::uint32_t gi = pf.child;
            PageHeader* gp = int_pool.frame(gp_id);

            if (node->count >= int_min) return;

            std::uint32_t* gc = internal_children(gp, C);
            const bool take_left = gi > 0;
            const std::uint32_t sib_id = take_left ? gc[gi - 1] : gc[gi + 1];
            PageHeader* sib = int_pool.frame(sib_id);
            const Key boundary = internal_seps(gp)[take_left ? gi - 1 : gi];

            if (sib->count > int_min) {
                if (take_left) {
                    // Rotate the rightmost child/separator of the left sibling
                    // into the front of `node`.
                    Key* qs = internal_seps(sib);
                    std::uint32_t* qc = internal_children(sib, C);
                    Key* ps = internal_seps(node);
                    std::uint32_t* pc = internal_children(node, C);
                    const Key q_last_sep = qs[sib->count - 1];
                    const std::uint32_t q_last_child = qc[sib->count];

                    std::memmove(pc + 1, pc,
                                 static_cast<std::size_t>(node->count + 1) *
                                     sizeof(std::uint32_t));
                    pc[0] = q_last_child;
                    std::memmove(ps + 1, ps,
                                 static_cast<std::size_t>(node->count) * sizeof(Key));
                    ps[0] = boundary;
                    ++node->count;
                    --sib->count;
                    internal_seps(gp)[gi - 1] = q_last_sep;
                } else {
                    // Rotate the leftmost child/separator of the right sibling
                    // into the back of `node`.
                    Key* qs = internal_seps(sib);
                    std::uint32_t* qc = internal_children(sib, C);
                    Key* ps = internal_seps(node);
                    std::uint32_t* pc = internal_children(node, C);
                    const std::uint32_t q_first_child = qc[0];
                    // qs[0] is the min of Q's second child; after Q loses its
                    // leftmost child it becomes the min of Q's remaining subtree,
                    // so it is the new parent boundary. Capture before shifting.
                    const Key q_first_sep = qs[0];

                    pc[node->count + 1] = q_first_child;
                    ps[node->count] = boundary;
                    ++node->count;
                    std::memmove(qs, qs + 1,
                                 static_cast<std::size_t>(sib->count - 1) * sizeof(Key));
                    std::memmove(qc, qc + 1,
                                 static_cast<std::size_t>(sib->count) *
                                     sizeof(std::uint32_t));
                    --sib->count;
                    internal_seps(gp)[gi] = q_first_sep;
                }
                account_locked();
                return;
            }

            // Merge the two internal nodes through the boundary separator.
            if (take_left) {
                merge_internal(sib, node, boundary);
                remove_internal_entry(gp, gi - 1, gi);
                release_page(node);
            } else {
                merge_internal(node, sib, boundary);
                remove_internal_entry(gp, gi, gi + 1);
                release_page(sib);
            }
            cur = gp_id;
            --d;
        }
    }

    // Merge `right` into `left`; `bound` is the separator in their common
    // parent between them. Counts guarantee the combined node fits capacity.
    void merge_internal(PageHeader* left, PageHeader* right, Key bound) {
        Key* ls = internal_seps(left);
        std::uint32_t* lc = internal_children(left, C);
        const Key* rs = internal_seps(right);
        const std::uint32_t* rc = internal_children(right, C);
        const std::uint16_t ln = left->count;
        const std::uint16_t rn = right->count;

        ls[ln] = bound;
        std::memcpy(ls + ln + 1, rs, static_cast<std::size_t>(rn) * sizeof(Key));
        std::memcpy(lc + (ln + 1), rc,
                    static_cast<std::size_t>(rn + 1) * sizeof(std::uint32_t));
        left->count = static_cast<std::uint16_t>(ln + 1 + rn);
    }

    // ---- scans --------------------------------------------------------

    template <class F>
    std::size_t scan_range_locked(Key lo, Key hi, F& emit) const {
        if (lo > hi) return 0;
        const PageHeader* p = root();
        while (p->kind == KIND_INTERNAL) {
            const Key* seps = internal_seps(p);
            const std::uint32_t ci = static_cast<std::uint32_t>(
                std::upper_bound(seps, seps + p->count, lo) - seps);
            p = get_page(p->child_kind, internal_children(p, C)[ci]);
        }

        std::size_t visited = 0;
        const Entry* entries = leaf_entries(p);
        std::uint32_t pos = static_cast<std::uint32_t>(
            std::lower_bound(entries, entries + p->count, lo,
                             [](const Entry& e, Key k) { return e.key < k; }) -
            entries);
        for (;;) {
            const std::uint32_t n = p->count;
            for (; pos < n; ++pos) {
                if (entries[pos].key > hi) return visited;
                ++visited;
                if (!emit(entries[pos])) return visited;
            }
            const std::uint32_t nx = p->next;
            if (nx == INVALID_ID) break;
            p = leaf_pool.frame(nx);
            entries = leaf_entries(p);
            pos = 0;
        }
        return visited;
    }

    std::vector<Entry> collect_scan_locked(Key lo, Key hi) const {
        std::vector<Entry> out;
        if (lo <= hi) {
            out.reserve(static_cast<std::size_t>(std::min<std::uint64_t>(
                live_entries, 1'000'000)));
        }
        auto push = [&](const Entry& e) -> bool {
            out.push_back(e);
            return true;
        };
        scan_range_locked(lo, hi, push);
        return out;
    }

    // ---- verification -------------------------------------------------

    bool verify_locked(std::string* report) const {
        std::string err;
        std::vector<unsigned char> seen_leaf(leaf_pool.id_high_water(), 0);
        std::vector<unsigned char> seen_int(int_pool.id_high_water(), 0);
        std::vector<std::uint32_t> dfs_leaves;
        std::uint64_t checked_leaves = 0;
        std::uint64_t checked_internals = 0;
        std::uint64_t lagging_summaries = 0;

        auto fail = [&](const std::string& msg) {
            if (report != nullptr) {
                std::ostringstream os;
                os << "verify failed: " << msg << "\n";
                *report = os.str();
            }
            return false;
        };

        struct Bounds {
            Key mn;
            Key mx;
            int depth;
        };

        // Recursive checker; depth is the number of edges to a leaf.
        std::function<bool(std::uint8_t, std::uint32_t, int, Bounds&)> check =
            [&](std::uint8_t kind, std::uint32_t id, int depth,
                Bounds& b) -> bool {
                if (kind == KIND_LEAF) {
                    if (id >= seen_leaf.size() || seen_leaf[id]) {
                        return fail("leaf id out of range or visited twice: " +
                                    std::to_string(id));
                    }
                    seen_leaf[id] = 1;
                    const PageHeader* p = leaf_pool.frame(id);
                    if (p->kind != KIND_LEAF) return fail("kind mismatch");
                    const std::uint32_t n = p->count;
                    if (n > C) return fail("leaf capacity exceeded");
                    if (depth > 0 && n < leaf_min)
                        return fail("non-root leaf underflow count=" +
                                    std::to_string(n));
                    const Entry* es = leaf_entries(p);
                    for (std::uint32_t i = 1; i < n; ++i) {
                        if (es[i - 1].key >= es[i].key)
                            return fail("leaf keys not strictly sorted");
                    }
                    if (n == 0) {
                        if (id != root_id || root_kind != KIND_LEAF)
                            return fail("unexpected empty non-root leaf");
                        b = Bounds{0, 0, 0};
                    } else {
                        b = Bounds{es[0].key, es[n - 1].key, 0};
                    }
                    dfs_leaves.push_back(id);
                    ++checked_leaves;
                    return true;
                }

                if (id >= seen_int.size() || seen_int[id]) {
                    return fail("internal id out of range or visited twice: " +
                                std::to_string(id));
                }
                seen_int[id] = 1;
                const PageHeader* p = int_pool.frame(id);
                if (p->kind != KIND_INTERNAL) return fail("kind mismatch");
                const std::uint32_t n = p->count;
                if (n < 1 || n > C) return fail("internal bad count");
                if (id != root_id && n < int_min)
                    return fail("non-root internal underflow count=" +
                                std::to_string(n));
                const Key* seps = internal_seps(p);
                for (std::uint32_t i = 1; i < n; ++i) {
                    if (seps[i - 1] >= seps[i])
                        return fail("separators not strictly sorted");
                }
                const std::uint8_t ck = p->child_kind;
                if (ck != KIND_LEAF && ck != KIND_INTERNAL)
                    return fail("bad child_kind");
                const std::uint32_t* kids = internal_children(p, C);
                std::vector<Bounds> cb(n + 1);
                int child_depth = -1;
                for (std::uint32_t i = 0; i <= n; ++i) {
                    if (!check(ck, kids[i], depth + 1, cb[i])) return false;
                    if (i == 0) child_depth = cb[i].depth;
                    else if (cb[i].depth != child_depth)
                        return fail("non-uniform leaf depth");
                }
                for (std::uint32_t i = 0; i < n; ++i) {
                    if (cb[i].mx >= seps[i]) {
                        return fail("child range crosses separator internal id=" +
                                    std::to_string(id) + " index=" +
                                    std::to_string(i) + " child_max=" +
                                    std::to_string(cb[i].mx) + " sep=" +
                                    std::to_string(seps[i]));
                    }
                    // Routing uses upper_bound(seps, key). A separator above
                    // the right child's minimum would skip that child; a
                    // separator slightly below it is a valid (lagging) summary
                    // after a delete-driven rebalance and stays routable.
                    if (seps[i] > cb[i + 1].mn) {
                        return fail("separator above child min internal id=" +
                                    std::to_string(id) + " index=" +
                                    std::to_string(i) + " sep=" +
                                    std::to_string(seps[i]) + " child_min=" +
                                    std::to_string(cb[i + 1].mn));
                    }
                    if (seps[i] < cb[i + 1].mn) ++lagging_summaries;
                }
                b.mn = cb[0].mn;
                b.mx = cb[n].mx;
                b.depth = child_depth + 1;
                ++checked_internals;
                return true;
            };

        Bounds root_bounds;
        if (!check(root_kind, root_id, 0, root_bounds)) return false;

        // Leaf chain must match DFS leaf order exactly. Descend the leftmost
        // path to find the chain head.
        std::uint32_t head;
        if (root_kind == KIND_INTERNAL) {
            const PageHeader* rp = root();
            const PageHeader* cp = rp;
            while (cp->kind == KIND_INTERNAL) {
                cp = get_page(cp->child_kind, internal_children(cp, C)[0]);
            }
            head = cp->id;
        } else {
            head = root_id;
        }

        std::vector<std::uint32_t> chain;
        std::uint32_t cur_id = head;
        while (cur_id != INVALID_ID) {
            const PageHeader* lp = leaf_pool.frame(cur_id);
            if (lp->kind != KIND_LEAF) return fail("chain points at non-leaf");
            chain.push_back(cur_id);
            if (lp->next == INVALID_ID) break;
            cur_id = lp->next;
        }
        if (chain.size() != dfs_leaves.size())
            return fail("leaf chain length != DFS leaf count");
        for (std::size_t i = 0; i < chain.size(); ++i) {
            if (chain[i] != dfs_leaves[i])
                return fail("leaf chain order differs from tree order");
            const PageHeader* lp = leaf_pool.frame(chain[i]);
            if (i == 0) {
                if (lp->prev != INVALID_ID) return fail("chain head prev");
            } else {
                if (lp->prev != chain[i - 1]) return fail("bad prev link");
                const Entry* a = leaf_entries(leaf_pool.frame(chain[i - 1]));
                const Entry* b = leaf_entries(lp);
                const std::uint32_t an = leaf_pool.frame(chain[i - 1])->count;
                if (an > 0 && lp->count > 0 && a[an - 1].key >= b[0].key)
                    return fail("adjacent leaves out of order");
            }
            if (i + 1 < chain.size()) {
                if (lp->next != chain[i + 1]) return fail("bad next link");
            } else if (lp->next != INVALID_ID) {
                return fail("chain tail next");
            }
        }

        if (checked_leaves != live_leaf_pages)
            return fail("reachable leaf count " + std::to_string(checked_leaves) +
                        " != live counter " + std::to_string(live_leaf_pages));
        if (checked_internals != live_internal_pages)
            return fail("reachable internal count " +
                        std::to_string(checked_internals) +
                        " != live counter " + std::to_string(live_internal_pages));

        if (report != nullptr) {
            std::ostringstream os;
            os << "ok: entries=" << live_entries << " leaves=" << checked_leaves
               << " internals=" << checked_internals << " height="
               << (root_kind == KIND_LEAF ? 1 : root_bounds.depth + 1)
               << " ratio_q1000=" << max_ratio_q1000
               << " lagging_summaries=" << lagging_summaries;
            *report = os.str();
        }
        return true;
    }

    std::string dump_locked() const {
        std::ostringstream os;
        dump_node(root_kind, root_id, 0, os);
        return os.str();
    }

    void dump_node(std::uint8_t kind, std::uint32_t id, int indent,
                   std::ostringstream& os) const {
        std::string pad(static_cast<std::size_t>(indent) * 2, ' ');
        if (kind == KIND_LEAF) {
            const PageHeader* p = leaf_pool.frame(id);
            os << pad << "L" << id << " n=" << p->count << " prev=" << p->prev
               << " next=" << p->next << " [";
            const Entry* es = leaf_entries(p);
            for (std::uint32_t i = 0; i < p->count; ++i) {
                if (i) os << ", ";
                os << es[i].key << "=" << es[i].value;
            }
            os << "]\n";
            return;
        }
        const PageHeader* p = int_pool.frame(id);
        os << pad << "I" << id << " n=" << p->count << " ck="
           << static_cast<int>(p->child_kind) << " seps=[";
        const Key* ss = internal_seps(p);
        for (std::uint32_t i = 0; i < p->count; ++i) {
            if (i) os << ", ";
            os << ss[i];
        }
        os << "] kids=[";
        const std::uint32_t* ks = internal_children(p, C);
        for (std::uint32_t i = 0; i <= p->count; ++i) {
            if (i) os << ", ";
            os << ks[i];
        }
        os << "]\n";
        for (std::uint32_t i = 0; i <= p->count; ++i)
            dump_node(p->child_kind, ks[i], indent + 1, os);
    }

    Stats stats_locked() const {
        Stats s;
        s.capacity = C;
        s.height = root_kind == KIND_LEAF ? 1 : [&] {
            std::uint32_t h = 1;
            const PageHeader* p = root();
            while (p->kind == KIND_INTERNAL) {
                p = get_page(p->child_kind, internal_children(p, C)[0]);
                ++h;
            }
            return h;
        }();
        s.live_entries = live_entries;
        s.live_leaf_pages = live_leaf_pages;
        s.live_internal_pages = live_internal_pages;
        s.live_pages = live_leaf_pages + live_internal_pages;
        s.page_pool_bytes = leaf_pool.slab_bytes() + int_pool.slab_bytes();
        s.metadata_bytes =
            leaf_pool.account_bytes() - leaf_pool.slab_bytes() +
            int_pool.account_bytes() - int_pool.slab_bytes();
        s.index_bytes = index_bytes_locked();
        s.peak_index_bytes = peak_index_bytes;
        s.peak_net_data_bytes = peak_net_bytes;
        s.peak_resource_ratio =
            peak_net_bytes ? static_cast<double>(peak_index_bytes) /
                                 static_cast<double>(peak_net_bytes)
                           : 0.0;
        s.max_live_ratio = max_ratio_q1000
                               ? static_cast<double>(max_ratio_q1000) / 1000.0
                               : 0.0;
        return s;
    }
};

// ---- public API -----------------------------------------------------------

PagedIndex::PagedIndex(Config config) : impl_(new Impl(config)) {}

PagedIndex::~PagedIndex() { delete impl_; }

bool PagedIndex::put(Key key, Value value) {
    std::unique_lock<std::shared_mutex> lock(impl_->mu);
    return impl_->put_locked(key, value);
}

bool PagedIndex::get(Key key, Value* out) const {
    std::shared_lock<std::shared_mutex> lock(impl_->mu);
    return impl_->get_locked(key, out);
}

bool PagedIndex::erase(Key key) {
    std::unique_lock<std::shared_mutex> lock(impl_->mu);
    return impl_->erase_locked(key);
}

std::size_t PagedIndex::size() const {
    std::shared_lock<std::shared_mutex> lock(impl_->mu);
    return static_cast<std::size_t>(impl_->live_entries);
}

bool PagedIndex::empty() const { return size() == 0; }

std::vector<Entry> PagedIndex::scan(Key lo, Key hi) const {
    std::shared_lock<std::shared_mutex> lock(impl_->mu);
    return impl_->collect_scan_locked(lo, hi);
}

std::vector<Entry> PagedIndex::scan_all() const {
    return scan(0, UINT64_MAX);
}

std::size_t PagedIndex::scan_range(
    Key lo, Key hi, const std::function<bool(const Entry&)>& callback) const {
    std::shared_lock<std::shared_mutex> lock(impl_->mu);
    return impl_->scan_range_locked(lo, hi, callback);
}

Stats PagedIndex::stats() const {
    std::shared_lock<std::shared_mutex> lock(impl_->mu);
    return impl_->stats_locked();
}

bool PagedIndex::verify(std::string* report) const {
    std::shared_lock<std::shared_mutex> lock(impl_->mu);
    return impl_->verify_locked(report);
}

std::string PagedIndex::dump() const {
    std::shared_lock<std::shared_mutex> lock(impl_->mu);
    return impl_->dump_locked();
}

}  // namespace pi
