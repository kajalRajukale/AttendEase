from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def role_required(*roles):
    def decorate(view_func):
        @wraps(view_func)
        @login_required
        def wrapped(request, *args, **kwargs):
            user = request.user
            if not user.is_active or not (user.is_superuser or user.role in roles):
                raise PermissionDenied
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorate


def is_course_teacher(user, course):
    return user.is_superuser or user.role == "admin" or course.teacher_id == user.pk
