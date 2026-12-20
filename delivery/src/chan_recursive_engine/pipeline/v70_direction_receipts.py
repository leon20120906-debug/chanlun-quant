"""Completed-only V26 direction-state continuation at an unchanged anchor.

The fingerprint is made from currently admitted alternatives, including absent
children and forced terminal branches, not the incumbent path. Unsupported
raw, formed and unbound states stay on the ordinary V26 loop.
"""
from collections import Counter,OrderedDict
import os
SHADOW=os.environ.get("V70_STATE_SHADOW")=="1"

def rank(score, size, origin):
    if score is None:return None
    # Here all usable children are pending: the first field is the exact
    # terminal source start, and the last length is its start minus size.
    if score[0]==(-size if origin else size):return False
    pos=3 if origin else 2
    lengths=score[pos]
    if not lengths:return False
    return (*score[:pos],(*lengths[:-1],lengths[-1]+size),*score[pos+1:])

def restore(score,size,origin):
    if score is None:return None
    pos=3 if origin else 2
    lens=score[pos]
    return (*score[:pos],(*lens[:-1],lens[-1]-size),*score[pos+1:])

def rebind(choice,size):
    if choice is None or choice[1]:return choice
    return (size,*choice[1:])

class DirectionReceipts:
    def __init__(self):
        self.stats=Counter()
        self.states=OrderedDict()
        self.max_entries=3072

    def fingerprint(self, options, prior, domain, start, size, origin,
                  costs, direct, waiting, overlap, origin_penalty):
        out=[]
        for row in options:
            e=int(row['end_offset'])+1
            d=str(row['direction'])
            if d==prior:continue
            if row.get('terminal_pending_reverse_completion') is True:
                child=direct.get((e,d))
                score,forced=child if child is not None else (None,None)
            else:
                score,forced=costs.get((e,d)),None
            norm=rank(score,size,origin)
            if norm is False:
                self.stats["closed_child_fallback"]+=1
                return None
            if norm is not None:
                out.append((e,d,norm,rebind(forced,-1),float(domain[e-1]['p2']),
                            max(0,min(2,int(row.get("strict_endpoint_extreme_score",0)))),
                            origin_penalty(row,e) if origin else 0,
                            e in waiting,(start,e) in overlap))
        return tuple(out)

    def get(self,key,through):
        ret=self.states.get(key)
        if ret is None or ret[0] not in (through,through-1):
            self.stats["miss"]+=1
            return None
        self.stats["hits"]+=1
        if ret[1][0] is not None:self.stats["hits_live_output"]+=1
        self.states.move_to_end(key)
        self.states[key]=(through,ret[1])
        return ret[1]

    def put(self,key,through,value,expected):
        if SHADOW and expected is not None:
            assert expected==value,(key,expected,value)
            self.stats["verified"]+=1
        self.states[key]=(through,value)
        self.states.move_to_end(key)
        if len(self.states)>self.max_entries:self.states.popitem(last=False)
