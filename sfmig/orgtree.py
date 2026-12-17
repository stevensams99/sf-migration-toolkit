"""Organisation hierarchy: walk up from any org unit to its section / department / division / directorate.

Built from the OrgLevels sheet of the mapping workbook, e.g.
    level        sources                          code_column    parent_column
    directorate  02._Directorate*                 externalCode
    division     03a._Division_to_Directorate*    externalCode   cust_toBusinessUnit.externalCode
    department   04a._Department_to_Division*     externalCode   cust_toDivision.externalCode
    section      05._Section_OU*                  externalCode   cust_toDepartment.externalCode
    orgunit      HRP1001*                         Object ID      Parent ID          (SAP structure, any depth)
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Optional

from .sap import find_column

log = logging.getLogger("sfmig.orgtree")


@dataclass
class Node:
    code: str
    level: str
    parent: str = ""
    name: str = ""


class OrgTree:
    def __init__(self):
        self.nodes: Dict[str, Node] = {}

    def add(self, code: str, level: str, parent: str = "", name: str = "") -> None:
        code = str(code).strip()
        if not code:
            return
        n = self.nodes.get(code)
        if n is None:
            self.nodes[code] = Node(code, level, str(parent or "").strip(), name)
        else:  # a node may be listed by a names file and a link file: merge
            if level and (not n.level or n.level == "orgunit"):
                n.level = level
            if parent and not n.parent:
                n.parent = str(parent).strip()
            if name and not n.name:
                n.name = name

    def __contains__(self, code) -> bool:
        return str(code).strip() in self.nodes

    def path(self, code: str) -> List[Node]:
        out, seen = [], set()
        cur = self.nodes.get(str(code).strip())
        while cur is not None and cur.code not in seen:
            out.append(cur)
            seen.add(cur.code)
            cur = self.nodes.get(cur.parent) if cur.parent else None
        return out

    def level_of(self, code: str, level: str) -> Optional[str]:
        """Code of the ancestor (or self) at `level`, None if the chain never reaches it."""
        for n in self.path(code):
            if n.level == level:
                return n.code
        return None

    def problems(self) -> List[str]:
        out = []
        for n in self.nodes.values():
            if n.parent and n.parent not in self.nodes:
                out.append(f"{n.level} {n.code}: parent {n.parent} does not exist")
        seen_cycles = set()
        for code in self.nodes:
            p = [x.code for x in self.path(code)]
            last = self.nodes[p[-1]]
            if last.parent and last.parent in p:
                cyc = tuple(sorted(p[p.index(last.parent):]))
                if cyc not in seen_cycles:
                    seen_cycles.add(cyc)
                    out.append("Cycle in org hierarchy: " + " -> ".join(cyc))
        return out


def build_org_tree(org_levels, tables, match_tables) -> OrgTree:
    tree = OrgTree()
    for lv in org_levels:
        for t in match_tables(lv.sources, tables):
            cc = find_column(t.df, lv.code_column)
            if cc is None:
                log.warning("OrgLevels %s: column %s not in %s", lv.level, lv.code_column, t.name)
                continue
            pc = find_column(t.df, lv.parent_column) if lv.parent_column else None
            nc = find_column(t.df, lv.name_column) if lv.name_column else None
            for r in t.df.to_dict("records"):
                tree.add(r.get(cc, ""), lv.level, r.get(pc, "") if pc else "", r.get(nc, "") if nc else "")
    return tree
