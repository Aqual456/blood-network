from labs.deadlock import experiment
from labs.race import race


async def test_race_lab_shows_the_bug_and_the_fix():
    naive, safe = await race("naive", 300, 60), await race("safe", 300, 60)
    assert naive["double_booked_units"] > 0
    assert safe["double_booked_units"] == 0
    assert safe["told_success"] == safe["distinct_units"] == 60


async def test_deadlock_lab():
    bare = await experiment("bare", 1, False, 1)
    assert (bare["deadlocks"], bare["committed"]) == (1, 1)
    retry = await experiment("retry", 1, False, 5)
    assert (retry["deadlocks"] >= 1, retry["committed"], retry["gave_up"]) == (True, 2, 0)
    ordered = await experiment("ordered", 5, True, 1)
    assert (ordered["deadlocks"], ordered["committed"]) == (0, 10)
