"""Loaded automatically by gunicorn from the working directory.

Newer gthread workers wake their main loop by writing one NUL byte into a pipe, and close that pipe while shutting down
without forgetting its file-descriptor number. A request thread finishing afterwards would write the byte into whatever
file has since been given that number, which could be a SQLite database. Keeping the pipe open until the process exits
(the kernel closes it then) removes that possibility. No effect on gunicorn versions without this pipe.
"""


def post_worker_init(worker):
    queue = getattr(worker, "method_queue", None)
    if queue is not None:
        queue.close = lambda: None
