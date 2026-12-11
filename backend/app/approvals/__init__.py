"""One approvals service for the whole system (v4.17, baseline fix 2, stage 1).

registry  every approval in the system: the route(s) that give it, the right needed, who must not approve it
          (the person who asked) and whether its number of levels can be set
service   the one two-person rule (not_same), approval levels (levels / set_levels) and multi-level approval (gated)
api       /api/approvals: the register with its levels and what is waiting for a further level
"""
