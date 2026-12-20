"""Exact range indexes for fixed-core role-order diagnostics.

Only finite builtin intervals enter this call-local index. Every candidate is
retained in its original order. The returned flags replace two quadratic
relation scans; unusual or invalid intervals keep the original scan path.
"""
from math import isfinite


def fixed_interval_role_relations(candidates):
    bounds = []
    for candidate in candidates:
        if type(candidate) is not dict:
            return None
        low, high = candidate.get("zd"), candidate.get("zg")
        if type(low) not in (int, float) or type(high) not in (int, float):
            return None
        try:
            low, high = float(low), float(high)
        except (ValueError, OverflowError):
            return None
        if not isfinite(low) or not isfinite(high) or low > high:
            return None
        bounds.append((low, high))
    if not bounds:
        return [], []
    coordinates = sorted({value for pair in bounds for value in pair})
    positions = {value: index for index, value in enumerate(coordinates)}
    indices = [(positions[low], positions[high]) for low, high in bounds]
    count = len(coordinates)

    # Later strict containers: a smaller left edge at an equal-or-higher
    # right edge, or an equal-or-smaller left edge at a higher right edge.
    suffix_max = [float("-inf")] * (count + 1)

    def prefix_max(stop):
        value = float("-inf")
        while stop:
            if suffix_max[stop] > value:
                value = suffix_max[stop]
            stop &= stop - 1
        return value

    contains_later = [False] * len(bounds)
    for index in range(len(bounds) - 1, -1, -1):
        _, high = bounds[index]
        low_index = indices[index][0]
        contains_later[index] = prefix_max(low_index) >= high or prefix_max(low_index + 1) > high
        position = low_index + 1
        while position <= count:
            if suffix_max[position] < high:
                suffix_max[position] = high
            position += position & -position

    size = 1 << (count - 1).bit_length()
    prior_min_start_by_end = [float("inf")] * (2 * size)
    prior_max_end_by_start = [float("-inf")] * (2 * size)

    def range_min(left, right):
        value = float("inf")
        left, right = left + size, right + size
        while left < right:
            if left & 1:
                if prior_min_start_by_end[left] < value:
                    value = prior_min_start_by_end[left]
                left += 1
            if right & 1:
                right -= 1
                if prior_min_start_by_end[right] < value:
                    value = prior_min_start_by_end[right]
            left //= 2
            right //= 2
        return value

    def range_max(left, right):
        value = float("-inf")
        left, right = left + size, right + size
        while left < right:
            if left & 1:
                if prior_max_end_by_start[left] > value:
                    value = prior_max_end_by_start[left]
                left += 1
            if right & 1:
                right -= 1
                if prior_max_end_by_start[right] > value:
                    value = prior_max_end_by_start[right]
            left //= 2
            right //= 2
        return value

    prior_partial_overlap = []
    seen = set()
    for (low, high), (low_index, high_index) in zip(bounds, indices):
        prior_partial_overlap.append(
            (low, high) in seen
            or range_min(low_index, high_index) < low
            or range_max(low_index + 1, high_index + 1) > high
        )
        seen.add((low, high))
        position = high_index + size
        if low < prior_min_start_by_end[position]:
            prior_min_start_by_end[position] = low
            position //= 2
            while position:
                value = min(prior_min_start_by_end[2 * position], prior_min_start_by_end[2 * position + 1])
                if value == prior_min_start_by_end[position]:
                    break
                prior_min_start_by_end[position] = value
                position //= 2
        position = low_index + size
        if high > prior_max_end_by_start[position]:
            prior_max_end_by_start[position] = high
            position //= 2
            while position:
                value = max(prior_max_end_by_start[2 * position], prior_max_end_by_start[2 * position + 1])
                if value == prior_max_end_by_start[position]:
                    break
                prior_max_end_by_start[position] = value
                position //= 2
    return contains_later, prior_partial_overlap

