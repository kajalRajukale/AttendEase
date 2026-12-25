from functools import wraps

from django.core.cache import cache
from django.http import HttpResponse


def rate_limit(*, limit, period, key_prefix):
    """Simple per-IP fixed-window limit using Django's configured cache."""
    def decorate(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            request = args[0] if args and hasattr(args[0], "method") else args[1]
            if request.method != "POST":
                return view_func(*args, **kwargs)
            ip = request.META.get("REMOTE_ADDR", "unknown")
            bucket = int(__import__("time").time() // period)
            key = f"attendease:{key_prefix}:{ip}:{bucket}"
            if cache.add(key, 1, timeout=period + 1):
                count = 1
            else:
                try:
                    count = cache.incr(key)
                except ValueError:
                    cache.set(key, 1, timeout=period + 1)
                    count = 1
            if count > limit:
                return HttpResponse("Too many attempts. Please wait and try again.", status=429)
            return view_func(*args, **kwargs)

        return wrapped

    return decorate
