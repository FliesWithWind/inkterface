"""Example code-tier data source. Runs in a guarded child process (not a sandbox), once per `interval`, for at most 20 s.

poll(settings, now) gets the source's settings (secrets included) and the current time as an aware datetime, and returns
a dict of plain JSON values. Its keys must be listed in "provides" in source.json; the host publishes them as
`ext.hello-code-source.<key>`. Raise an exception to report a failed poll; the host keeps the last values and backs off.
"""


def poll(settings, now):
    return {"greeting": settings["greeting"], "minute": now.minute}
