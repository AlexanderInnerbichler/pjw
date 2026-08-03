"""One panel per tab.

Each is a plain `tk.Frame` with a `refresh(state)` method and no knowledge of
where rows came from, so live data and replayed data reach identical code.
"""
