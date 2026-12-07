"""Real Google result order for a keyword, on a fixed monthly budget (defect 82).

Scrapling is banned by the owner, and the app cannot read Google's result
order by itself, so the order comes from one paid-per-call provider whose free
plan is 250 searches a month. Everything in this package exists to spend that
budget deliberately: a cache first, a daily and monthly cap second, and a
minimum gap between calls third.
"""
