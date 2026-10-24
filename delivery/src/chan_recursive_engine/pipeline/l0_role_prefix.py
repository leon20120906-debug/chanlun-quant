"""Conservative open-prefix feasibility for the V9 role-alternative policy.

A forming suffix is NOT a completed odd walk. This checker permits a partially
known future core and an unfinished final pair, but must not hide an already
complete center in entry/connector or ignore independent-member DD/GG conflicts.
It rejects only if every admissible role frontier is blocked. No invented price
rows, maximum tail length, or earliest-canonical-core veto is used.
"""
from __future__ import annotations
from typing import Any, Mapping, Sequence

from .l0_movement_classifier import _v33_non_extreme_front_pair_facts

ROLE_FRONTIER_FAILURE = "forming_no_legal_role_frontier"

class V9OpenRolePrefixIndex:
    def __init__(
        self,
        rows: Sequence[Mapping[str, Any]],
        *,
        preserve_non_extreme_front_members: bool = False,
    ) -> None:
        self.rows = [dict(r) for r in rows]
        self.preserve_non_extreme_front_members = bool(
            preserve_non_extreme_front_members
        )
        self.lows = [float(r.get("low", min(r["p1"],r["p2"]))) for r in rows]
        self.highs = [float(r.get("high", max(r["p1"],r["p2"]))) for r in rows]
        self.dirs = [str(r.get("direction") or r.get("dir") or
                         ("up" if r["p2"]>r["p1"] else "down")).lower() for r in rows]
        self.cores: dict[int,tuple[float,float]] = {}
        for k in range(max(0,len(rows)-2)):
            zd=max(self.lows[k:k+3]);zg=min(self.highs[k:k+3])
            if zd<=zg:self.cores[k]=(zd,zg)
        self.cache: dict[tuple[int,int],dict[str,Any] | None] = {}

    def _complete_center(self, start: int, end: int) -> bool:
        if end-start+1<5:return False
        reverse="down" if self.dirs[start]=="up" else "up"
        return any(k in self.cores and self.dirs[k]==reverse
                   for k in range(start+1,end-2))

    def _nine_center(self, start: int, end: int) -> bool:
        if end-start+1<11:return False
        reverse="down" if self.dirs[start]=="up" else "up"
        for k in range(start+1,end-8):
            z=self.cores.get(k)
            if z is not None and self.dirs[k]==reverse and all(
                self.lows[j]<=z[1] and self.highs[j]>=z[0]
                for j in range(k+3,k+9)
            ):return True
        return False

    def witness(self, start: int=0, end: int | None=None) -> dict[str,Any] | None:
        end=len(self.rows)-1 if end is None else int(end)
        start=int(start);key=(start,end)
        if key in self.cache:return self.cache[key]
        if start<0 or end>=len(self.rows) or end-start+1<5:return None
        if any(r.get("is_sure") is False for r in self.rows[start:end+1]):return None
        if any(self.dirs[k] not in {"up","down"} for k in range(start,end+1)):return None
        if any(self.dirs[k]==self.dirs[k+1] for k in range(start,end)):return None
        reverse="down" if self.dirs[start]=="up" else "up"
        # Include the earliest still-partial/unseen opposite-direction core.
        # Its unknown prices are unconstrained, which is conservative: it may
        # keep a frontier alive, but can never create a false hard rejection.
        positions=list(range(start+1,end+3,2))
        full={k:self.cores[k] for k in positions if k+2<=end and k in self.cores}
        members={}
        for k,z in full.items():
            last=k+2;scan=k+3
            while scan+1<=end and all(self.lows[j]<=z[1] and self.highs[j]>=z[0] for j in (scan,scan+1)):
                last=scan+1;scan+=2
            members[k]=(last,min(self.lows[k:last+1]),max(self.highs[k:last+1]))

        def omits_required_front_pair(
            core_start: int,
            connector_start: int,
        ) -> bool:
            if not self.preserve_non_extreme_front_members:
                return False
            facts = _v33_non_extreme_front_pair_facts(
                self.rows,
                walk_direction=self.dirs[start],
                connector_start=connector_start,
                selected_core_start=core_start,
            )
            if facts is None or not facts["requires_front_member_preservation"]:
                return False
            earlier = int(facts["earlier_core_start_relative_offset"])
            earlier_member = members.get(earlier)
            return bool(
                earlier in full
                and earlier_member is not None
                and int(earlier_member[0]) >= int(core_start) + 2
            )

        rejected:set[str]=set();examined=0
        # A state retains all selected member envelopes. Different earlier
        # assignments are not merged; a later pair checks every actual center.
        stack:list[tuple[tuple[int,int,float,float],...]]=[]
        for k in positions:
            if self._complete_center(start,min(k-1,end)):
                rejected.add("entry_contains_complete_center");break
            if k+2>end:
                self.cache[key]=None;return None
            if k not in full:continue
            if omits_required_front_pair(k,start):
                rejected.add("non_extreme_front_members_omitted");continue
            last,dd,gg=members[k]
            if last-k+1>=9 and last<end:
                rejected.add("center_segment_count_gte_9");continue
            stack.append(((k,last,dd,gg),))
        while stack:
            chain=stack.pop();examined+=1
            k,last,dd,gg=chain[-1];zd,zg=full[k]
            # No confirmed independent core+leave yet: a terminal leave or
            # current center can still grow, unless a complete nine is hidden.
            mandatory=[q for q,z in full.items() if q>last and q+3<=end
                       and (z[1]<zd or z[0]>zg)]
            if not mandatory and not self._nine_center(last+1,end):
                self.cache[key]=None;return None
            if self._nine_center(last+1,end):rejected.add("center_segment_count_gte_9")
            for q in positions:
                if q<=last:continue
                if self._complete_center(last+1,min(q-1,end)):
                    rejected.add("inter_center_connector_contains_complete_center");break
                if q+2>end:
                    self.cache[key]=None;return None
                z=full.get(q)
                if z is None or not (z[1]<zd or z[0]>zg):continue
                if omits_required_front_pair(q,last+1):
                    rejected.add("non_extreme_front_members_omitted");continue
                qend,qdd,qgg=members[q]
                if qend-q+1>=9 and qend<end:
                    rejected.add("center_segment_count_gte_9");continue
                if any(max(cdd,qdd)<=min(cgg,qgg) for _,_,cdd,cgg in chain):
                    rejected.add("center_dd_gg_overlap");continue
                stack.append((*chain,(q,qend,qdd,qgg)))
        result={"rule":ROLE_FRONTIER_FAILURE,"source_start_seg_idx":int(self.rows[start]["idx"]),
                "source_end_seg_idx":int(self.rows[end]["idx"]),"all_source_atoms_confirmed":True,
                "role_frontiers_examined":examined,"blocking_conditions":sorted(rejected),
                "allows_partial_future_core":True,"canonical_interpretation_not_frozen":True}
        self.cache[key]=result;return result
