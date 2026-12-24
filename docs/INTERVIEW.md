# Interview practice

Answer aloud before opening the code. Each question points to where the evidence is.

**Transactions and locking**
1. Both versions in `labs/race.py` use a transaction. Why does one still double-book?
2. Two transactions read the same row as AVAILABLE. One commits RESERVED. What exactly does the other see after its lock request, under READ COMMITTED and under REPEATABLE READ?
3. SKIP LOCKED can report a shortage that does not exist. When? What does `claim_units` do about it, and which case remains?
4. Why is the unique index there if the lock already works?
5. Why `clock_timestamp()` rather than `now()` in the expiry check?
6. In `labs/deadlock.py`, retry and lock ordering both finish all ten transactions. Why is one about 40 times slower?

**Indexes and planning**
7. Why did an opaque SQL function force a sequential scan? What stops PostgreSQL inlining a function?
8. Why does column order in `blood_unit_match_ix` remove a sort?
9. Rewriting the monthly query alone gained 1.1x. What did the index add?

**Replication and recovery**
10. The client was told "committed", and the row is gone. Which setting allowed that?
11. Synchronous commits took about 43 ms on a 20 ms link. Where does the time go?
12. Why `ANY 1` of two replicas instead of one synchronous replica?
13. What could go wrong if the old primary came back after promotion?

**Events**
14. The relay crashes after Kafka acknowledges but before marking the row. What happens next?
15. Why may Dispatched be consumed before Confirmed?
16. Is this exactly-once? Defend your answer.

**Security and design**
17. What does row-level security protect against here, and what does it not?
18. A refresh token is used twice. Why end both sessions?
19. The network grows to 10,000 hospitals. What breaks first, and how would you know?
20. A nationwide emergency sends every request to one city. Which resource becomes hot?
