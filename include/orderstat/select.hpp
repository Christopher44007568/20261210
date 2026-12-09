#pragma once

// orderstat: exact batch order-statistics selection for integral arrays.
//
// Algorithm: MSD radix select. Each pass builds a 2^16-bucket histogram of
// the next most-significant key digit over the elements still in scope,
// narrowing the value range that contains every requested rank. Passes never
// modify the input and use only O(threads * 2^16) counters plus a bounded
// collect buffer (<= min(n/8, 2^24) elements), so peak memory stays far
// below 1.2x the input array. Results are exact (no approximation, no
// value-range assumptions) and identical to sort-then-index.

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <thread>
#include <type_traits>
#include <utility>
#include <vector>

namespace orderstat {

// Inclusive range of positions that `value` occupies in the fully sorted
// order of the input (all tied positions).
struct tie_range {
  std::size_t first = 0;
  std::size_t last = 0;
};

template <typename T>
struct order_result {
  T value{};
  tie_range ties{};
};

struct options {
  unsigned num_threads = 0;  // 0 => auto (hardware_concurrency)
};

namespace detail {

template <typename T>
struct key_traits {
  static_assert(std::is_integral<T>::value,
                "orderstat: only integral element types are supported");
  static_assert(sizeof(T) <= 8,
                "orderstat: element types up to 64 bits are supported");
  using U = typename std::make_unsigned<T>::type;
  static constexpr unsigned bits = sizeof(T) * 8;
  static constexpr U sign_bit = U(1) << (bits - 1);

  // Order-preserving map to an unsigned key (flips the sign bit for signed
  // types so the full value range, including extremes, is handled exactly).
  static constexpr U to_key(T v) {
    U u = static_cast<U>(v);
    if (std::is_signed<T>::value) u ^= sign_bit;
    return u;
  }
  static constexpr T from_key(U k) {
    if (std::is_signed<T>::value) k ^= sign_bit;
    return static_cast<T>(k);
  }
};

template <typename T>
class solver {
  using traits = key_traits<T>;
  using U = typename traits::U;

  static constexpr unsigned BITS = traits::bits;
  static constexpr unsigned DIG = BITS < 16 ? BITS : 16;
  static constexpr std::size_t BUCKETS = std::size_t(1) << DIG;
  static constexpr U DIG_MASK = static_cast<U>(BUCKETS - 1);
  static constexpr std::size_t SMALL_CUTOFF = 2048;
  static constexpr std::uint64_t COLLECT_CAP = std::uint64_t(1) << 24;

  struct item {
    std::size_t rank;  // global 0-based rank into the full sorted order
    std::size_t qidx;  // index into the output vector
  };

 public:
  solver(const T* data, std::size_t n, unsigned threads,
         std::vector<order_result<T>>& out)
      : data_(data), n_(n), threads_(threads < 1 ? 1 : threads), out_(out) {}

  void run(const std::size_t* ranks, std::size_t num_ranks) {
    if (num_ranks == 0) return;
    if (n_ <= SMALL_CUTOFF) {
      small_select(ranks, num_ranks);
      return;
    }
    std::vector<item> items;
    items.reserve(num_ranks);
    for (std::size_t i = 0; i < num_ranks; ++i) items.push_back({ranks[i], i});
    solve(/*prefix=*/0, /*shift=*/BITS - DIG, /*base=*/0, std::move(items));
  }

 private:
  unsigned pick_threads() const {
    std::size_t max_useful = n_ / 65536 + 1;
    unsigned nt = threads_;
    if (nt > max_useful) nt = static_cast<unsigned>(max_useful);
    return nt < 1 ? 1 : nt;
  }

  template <typename F>
  void parallel_chunks(unsigned nt, F&& f) const {
    if (nt <= 1) {
      f(0, 0, n_);
      return;
    }
    std::vector<std::thread> pool;
    pool.reserve(nt - 1);
    std::size_t chunk = (n_ + nt - 1) / nt;
    for (unsigned t = 1; t < nt; ++t) {
      std::size_t lo = static_cast<std::size_t>(t) * chunk;
      std::size_t hi = lo + chunk < n_ ? lo + chunk : n_;
      pool.emplace_back([&f, t, lo, hi] { f(t, lo, hi); });
    }
    f(0, 0, chunk < n_ ? chunk : n_);
    for (auto& th : pool) th.join();
  }

  void small_select(const std::size_t* ranks, std::size_t num_ranks) const {
    std::vector<T> buf(data_, data_ + n_);
    std::sort(buf.begin(), buf.end());
    for (std::size_t i = 0; i < num_ranks; ++i) {
      std::size_t r = ranks[i];
      T v = buf[r];
      std::size_t lo = static_cast<std::size_t>(
          std::lower_bound(buf.begin(), buf.end(), v) - buf.begin());
      std::size_t hi = static_cast<std::size_t>(
          std::upper_bound(buf.begin(), buf.end(), v) - buf.begin());
      out_[i] = {v, {lo, hi - 1}};
    }
  }

  struct scan_result {
    std::vector<std::uint64_t> hist;  // size BUCKETS
    U min_key;
    U max_key;
    std::uint64_t total;
  };

  // One histogram pass over the elements whose key bits above `shift + DIG`
  // equal `prefix`. Also tracks min/max key in scope for early termination.
  scan_result scan(U prefix, unsigned shift) const {
    const unsigned hi = shift + DIG;
    const bool all = hi >= BITS;
    unsigned nt = pick_threads();
    std::vector<std::vector<std::uint64_t>> locals(
        nt, std::vector<std::uint64_t>(BUCKETS, 0));
    std::vector<U> mins(nt, std::numeric_limits<U>::max());
    std::vector<U> maxs(nt, 0);

    parallel_chunks(nt, [&](unsigned t, std::size_t lo, std::size_t hi_idx) {
      std::vector<std::uint64_t>& h = locals[t];
      U mn = std::numeric_limits<U>::max();
      U mx = 0;
      for (std::size_t i = lo; i < hi_idx; ++i) {
        U k = traits::to_key(data_[i]);
        if (!all && (k >> hi) != prefix) continue;
        ++h[(k >> shift) & DIG_MASK];
        if (k < mn) mn = k;
        if (k > mx) mx = k;
      }
      mins[t] = mn;
      maxs[t] = mx;
    });

    scan_result r;
    r.hist.assign(BUCKETS, 0);
    r.min_key = *std::min_element(mins.begin(), mins.end());
    r.max_key = *std::max_element(maxs.begin(), maxs.end());
    r.total = 0;
    for (std::size_t b = 0; b < BUCKETS; ++b)
      for (unsigned t = 0; t < nt; ++t) r.hist[b] += locals[t][b];
    for (std::size_t b = 0; b < BUCKETS; ++b) r.total += r.hist[b];
    return r;
  }

  std::uint64_t collect_threshold() const {
    std::uint64_t t = n_ / 8;
    if (t > COLLECT_CAP) t = COLLECT_CAP;
    return t < 1 ? 1 : t;
  }

  void solve(U prefix, unsigned shift, std::uint64_t base,
             std::vector<item> items) {
    scan_result r = scan(prefix, shift);

    // All in-scope elements are identical: answer every rank directly.
    if (r.min_key == r.max_key) {
      order_result<T> res{traits::from_key(r.min_key),
                          {base, base + r.total - 1}};
      for (const item& it : items) out_[it.qidx] = res;
      return;
    }

    // Inclusive prefix sums over buckets.
    std::vector<std::uint64_t> incl(BUCKETS);
    std::uint64_t acc = 0;
    for (std::size_t b = 0; b < BUCKETS; ++b) {
      acc += r.hist[b];
      incl[b] = acc;
    }

    // Group items by the bucket that contains their rank.
    std::vector<std::pair<std::uint32_t, item>> tagged;
    tagged.reserve(items.size());
    for (const item& it : items) {
      std::uint64_t rel = static_cast<std::uint64_t>(it.rank) - base;
      std::size_t b = static_cast<std::size_t>(
          std::lower_bound(incl.begin(), incl.end(), rel + 1) - incl.begin());
      tagged.emplace_back(static_cast<std::uint32_t>(b), it);
    }
    std::sort(tagged.begin(), tagged.end(),
              [](const std::pair<std::uint32_t, item>& a,
                 const std::pair<std::uint32_t, item>& b) {
                return a.first < b.first;
              });

    std::size_t i = 0;
    while (i < tagged.size()) {
      std::size_t j = i;
      while (j < tagged.size() && tagged[j].first == tagged[i].first) ++j;
      std::uint32_t b = tagged[i].first;
      std::vector<item> group;
      group.reserve(j - i);
      for (std::size_t k = i; k < j; ++k) group.push_back(tagged[k].second);

      std::uint64_t cnt = r.hist[b];
      std::uint64_t child_base = base + incl[b] - cnt;
      U child_prefix = static_cast<U>((prefix << DIG) | static_cast<U>(b));

      if (shift == 0) {
        // All key bits determined: exact value and exact tie range.
        order_result<T> res{traits::from_key(child_prefix),
                            {child_base, child_base + cnt - 1}};
        for (const item& it : group) out_[it.qidx] = res;
      } else if (cnt <= collect_threshold()) {
        collect_and_solve(child_prefix, shift, child_base, cnt,
                          std::move(group));
      } else {
        solve(child_prefix, shift - DIG, child_base, std::move(group));
      }
      i = j;
    }
  }

  // Gather the (few) elements of one bucket and finish locally.
  void collect_and_solve(U child_prefix, unsigned shift,
                         std::uint64_t child_base, std::uint64_t cnt,
                         std::vector<item> group) {
    unsigned nt = pick_threads();
    std::vector<std::vector<T>> locals(nt);
    parallel_chunks(nt, [&](unsigned t, std::size_t lo, std::size_t hi) {
      std::vector<T>& out = locals[t];
      for (std::size_t i = lo; i < hi; ++i) {
        U k = traits::to_key(data_[i]);
        if ((k >> shift) == child_prefix) out.push_back(data_[i]);
      }
    });
    std::vector<T> buf;
    buf.reserve(static_cast<std::size_t>(cnt));
    for (std::vector<T>& v : locals)
      buf.insert(buf.end(), v.begin(), v.end());

    if (group.size() == 1) {
      std::size_t pos = static_cast<std::size_t>(
          static_cast<std::uint64_t>(group[0].rank) - child_base);
      std::nth_element(buf.begin(), buf.begin() + pos, buf.end());
      T v = buf[pos];
      std::uint64_t less = 0, eq = 0;
      for (const T& x : buf) {
        less += x < v;
        eq += x == v;
      }
      out_[group[0].qidx] = {v, {child_base + less, child_base + less + eq - 1}};
    } else {
      std::sort(buf.begin(), buf.end());
      for (const item& it : group) {
        std::size_t pos = static_cast<std::size_t>(
            static_cast<std::uint64_t>(it.rank) - child_base);
        T v = buf[pos];
        std::uint64_t lo = static_cast<std::uint64_t>(
            std::lower_bound(buf.begin(), buf.end(), v) - buf.begin());
        std::uint64_t hi = static_cast<std::uint64_t>(
            std::upper_bound(buf.begin(), buf.end(), v) - buf.begin());
        out_[it.qidx] = {v, {child_base + lo, child_base + hi - 1}};
      }
    }
  }

  const T* data_;
  std::size_t n_;
  unsigned threads_;
  std::vector<order_result<T>>& out_;
};

}  // namespace detail

// Select the elements that would sit at sorted positions `ranks[0..num_ranks)`
// (0-based) in `data[0..n)`, together with the full tie range of each value.
// The input is never modified and no state is kept between calls.
//
// Throws std::invalid_argument if pointers are null while needed.
// Throws std::out_of_range if n == 0 with any rank requested, or any
// rank >= n.
template <typename T>
std::vector<order_result<T>> select_orders(const T* data, std::size_t n,
                                           const std::size_t* ranks,
                                           std::size_t num_ranks,
                                           options opt = options{}) {
  if (num_ranks == 0) return {};
  if (ranks == nullptr) throw std::invalid_argument("orderstat: null ranks");
  if (n > 0 && data == nullptr)
    throw std::invalid_argument("orderstat: null data");
  for (std::size_t i = 0; i < num_ranks; ++i)
    if (ranks[i] >= n) throw std::out_of_range("orderstat: rank out of range");

  unsigned threads = opt.num_threads;
  if (threads == 0) {
    threads = std::thread::hardware_concurrency();
    if (threads == 0) threads = 1;
  }
  std::vector<order_result<T>> out(num_ranks);
  detail::solver<T> s(data, n, threads, out);
  s.run(ranks, num_ranks);
  return out;
}

template <typename T>
std::vector<order_result<T>> select_orders(const std::vector<T>& data,
                                           const std::vector<std::size_t>& ranks,
                                           options opt = options{}) {
  return select_orders(data.data(), data.size(), ranks.data(), ranks.size(),
                       opt);
}

template <typename T>
order_result<T> select_order(const T* data, std::size_t n, std::size_t rank,
                             options opt = options{}) {
  return select_orders(data, n, &rank, 1, opt).front();
}

template <typename T>
order_result<T> select_order(const std::vector<T>& data, std::size_t rank,
                             options opt = options{}) {
  return select_order(data.data(), data.size(), rank, opt);
}

}  // namespace orderstat
