"""The closed loop: notice -> change itself -> verify -> keep or roll back -> learn from the outcome.

JARVIS could already write itself a skill, rewrite its own source and curate its own memory. What it
could not do was tell whether any of that had made it *better*. A system that changes itself without
measuring the result is not evolving; it is drifting, and it will drift downhill as readily as up.

So this package gives it the missing half:

    ledger      every self-change decision, append-only, so the record cannot be quietly rewritten
    cases       the benchmark grows from real use - every bug its own tests caught, every real crash
    bench       fixed tasks plus learned ones, scored, with a rolling-mean baseline and a noise margin
    telemetry   how every skill actually behaves in use, crashes weighed apart from error answers
    probation   a new or repaired skill is watched, and reverted if it is worse than what it replaced
    trust       autonomy earned per kind of change, rather than one switch for everything

The design is Shivam's, from the evolution loop he built for another assistant. None of that code is
here: it lives under a licence that forbids publishing it, and this repository is public. What is here
is the same machinery written against JARVIS's own skills, which answer in sentences rather than return
values - so a case is "ask this, expect that in the answer", and the benchmark measures the whole path
from words to result rather than one function in the middle.
"""
