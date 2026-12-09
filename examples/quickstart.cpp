#include "stable_partition/stable_partition.hpp"

#include <iostream>
#include <vector>

struct Record {
    std::uint64_t id;
    std::uint64_t key;
};

int main() {
    std::vector<Record> records = {
        {0, 1}, {1, 2}, {2, 3}, {3, 4}, {4, 5}, {5, 6}
    };

    stable_partition::StablePartitionKernel<Record> kernel(
        stable_partition::Options{0, 4096});
    stable_partition::Report report = kernel.partition(
        records, [](const Record& record) { return record.key % 2 == 0; });

    if (!report.ok()) {
        std::cerr << "partition failed at index " << report.error->index << '\n';
        return 1;
    }

    std::cout << "true=" << report.true_count << " false=" << report.false_count << '\n';
    for (const Record& record : records) {
        std::cout << record.id << ':' << record.key << ' ';
    }
    std::cout << '\n';
    return 0;
}
