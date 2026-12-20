"""Cache V26 comparator proofs only for a complete ordered active entry set.

This is not a path-skip decision. Terminal position and hard admissions are
still computed for this frame, as is the winning score among retained options.
"""
from collections import Counter,OrderedDict
from dataclasses import replace

class RankReceipts:
    def __init__(self,limit=4096):
        self.book=OrderedDict()
        self.stats=Counter()
        self.limit=limit

    def prefer(self, native, viable, *, terminal_p2_by_end, **mode):
        # Exact native ranking for the other mode reads complete downstream
        # scores during dominance comparisons, or terminal start as score[0].
        # Do not reuse those states using this reduced fact set.
        extreme=mode['extreme_first_completed_cut']
        has_complete=any(x[4]=='complete' for x in viable)
        single_formed=any(x[4]=='formed_live' for x in viable) and len({x[3] for x in viable if x[4]=='formed_live'})==1
        tail_priority=bool(extreme and mode['origin_priority'] and
                           mode['prefer_long_forming_tail'] and
                           mode['structure_domain_reaches_physical_tail'] and single_formed)
        if not viable or (not (extreme and has_complete or tail_priority) and (mode['origin_priority'] or mode['v35_terminal_start_priority'])):
            self.stats['not_supported']+=1
            return native(viable,terminal_p2_by_end=terminal_p2_by_end,**mode)
        ranking_only=extreme and (has_complete or tail_priority)
        # For V43 extreme-first, a formed terminal's moving endpoint/price
        # never enters the comparison against completed extrema.
        inputs=[]
        for x in viable:
            end,direction,kind=x[1],x[3],x[4]
            inputs.append(((-1 if kind=='formed_live' else end) if ranking_only else end,direction,kind,
                           None if ranking_only and (tail_priority or kind=='formed_live') else terminal_p2_by_end[end]))
        key=(tuple(mode.items()),tuple(inputs))
        found=self.book.get(key)
        if found is not None:
            self.stats['hits']+=1
            self.book.move_to_end(key)
            template,indices=found
            return replace(template,entries=tuple(viable[i] for i in indices))
        self.stats['misses']+=1
        result=native(viable,terminal_p2_by_end=terminal_p2_by_end,**mode)
        indices={id(x):i for i,x in enumerate(viable)}
        self.book[key]=replace(result,entries=()),tuple(indices[id(x)] for x in result.entries)
        if len(self.book)>self.limit:self.book.popitem(last=False)
        return result
