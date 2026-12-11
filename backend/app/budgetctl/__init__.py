"""Budget control (v4.23): nobody spends money that is not in the approved budget.

A vote is a budget line of a financial year (the approved version in force). Available = budget − actual − open commitments.
Requisitions reserve budget when approved (PRE), purchase orders and contracts commit it (COMMIT), postings spend it; a
cancellation releases it. Warnings from 80 % used, a hard stop at 100 % that only an override approved by the finance manager
lifts. Two people racing for the last shilling of a vote are serialised by a lock on the vote.
See core, requisitions, statement, api."""
