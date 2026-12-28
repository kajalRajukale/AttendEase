import hashlib
from functools import wraps

from django.core.cache import cache
from django.http import HttpResponse


def rate_limit(*, limit, period, key_prefix, field=None):
    """Fixed-window limit using Django's configured cache.

    Counts per signed-in user, otherwise per IP: a whole class often shares one campus IP.
    With field, that POST value (for example the username) gets its own counter.
    """
    def decorate(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            request = args[0] if args and hasattr(args[0], "method") else args[1]
            if request.method != "POST":
                return view_func(*args, **kwargs)
            who = f"user-{request.user.pk}" if request.user.is_authenticated else request.META.get("REMOTE_ADDR", "unknown")
            if field:
                who += ":" + hashlib.sha256(request.POST.get(field, "").strip().lower().encode()).hexdigest()
            bucket = int(__import__("time").time() // period)
            key = f"attendease:{key_prefix}:{who}:{bucket}"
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
