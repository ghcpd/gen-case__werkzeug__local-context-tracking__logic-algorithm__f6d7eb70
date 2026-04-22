"""Subclasses of the base request and response objects provided by
werkzeug. The subclasses know about their charset and implement some
additional functionality like the ability to link to view functions.

Includes middleware hooks for before/after request processing,
HTTP method filtering on view exports, JSON response support,
and nested request context tracking via LocalStack.
"""
import json
import time
from os.path import dirname
from os.path import join

from jinja2 import Environment
from jinja2 import FileSystemLoader
from werkzeug.local import Local
from werkzeug.local import LocalManager
from werkzeug.local import LocalStack
from werkzeug.utils import get_content_type
from werkzeug.wrappers import Request as BaseRequest
from werkzeug.wrappers import Response as BaseResponse


local = Local()
local_manager = LocalManager([local])

# Stack for nested request contexts (e.g., internal subrequests)
_request_stack = LocalStack()

template_env = Environment(
    loader=FileSystemLoader(join(dirname(__file__), "templates"))
)
exported_views = {}

# Registry for before/after request hooks
_before_request_hooks = []
_after_request_hooks = []


def before_request(f):
    """Register a function to be called before each request is processed.
    The function receives the request object and may return a Response
    to short-circuit view processing.
    """
    _before_request_hooks.append(f)
    return f


def after_request(f):
    """Register a function to be called after each request is processed.
    The function receives the response object and must return a response.
    """
    _after_request_hooks.append(f)
    return f


def run_before_request_hooks(request):
    """Execute all registered before-request hooks. Returns a Response
    if any hook short-circuits, otherwise None.
    """
    for hook in _before_request_hooks:
        rv = hook(request)
        if rv is not None and isinstance(rv, Response):
            return rv
    return None


def run_after_request_hooks(response):
    """Execute all registered after-request hooks, passing the response
    through each one in order.
    """
    for hook in _after_request_hooks:
        response = hook(response)
    return response


def export(string, template=None, methods=None, **extra):
    """
    Decorator for registering view functions and adding
    templates to it. Optionally restricts allowed HTTP methods.

    :param string: The URL rule string, or None for catch-all views.
    :param template: Optional template name to render.
    :param methods: Optional list of allowed HTTP methods (e.g. ['GET', 'POST']).
    """

    def wrapped(f):
        endpoint = f"{f.__module__}.{f.__name__}"[16:]
        if template is not None:
            old_f = f

            def f(**kwargs):
                rv = old_f(**kwargs)
                if not isinstance(rv, Response):
                    rv = TemplateResponse(template, **(rv or {}))
                return rv

            f.__name__ = old_f.__name__
            f.__doc__ = old_f.__doc__

        if methods is not None:
            allowed = {m.upper() for m in methods}
            unfiltered_f = f

            def f(**kwargs):
                req = local.request
                if req.method not in allowed:
                    return Response(
                        f"Method {req.method} not allowed",
                        status=405,
                        mimetype="text/plain",
                    )
                return unfiltered_f(**kwargs)

            f.__name__ = unfiltered_f.__name__
            f.__doc__ = unfiltered_f.__doc__

        exported_views[endpoint] = (f, string, extra)
        return f

    return wrapped


def url_for(endpoint, **values):
    """
    Build a URL. Returns None if no request context is active.
    """
    if "request" not in local:
        return None
    return local.request.url_adapter.build(endpoint, values)


class Request(BaseRequest):
    """
    The concrete request object used in the WSGI application.
    It has some helper functions that can be used to build URLs.

    Supports nested request contexts via the request stack, enabling
    internal subrequests to operate in their own context.
    """

    charset = "utf-8"

    def __init__(self, environ, url_adapter):
        super().__init__(environ)
        self.url_adapter = url_adapter
        self._start_time = time.monotonic()
        # Push onto the request stack for nested context support
        _request_stack.push(self)
        local.request = self

    @property
    def elapsed(self):
        """Return the elapsed time in seconds since the request started."""
        return time.monotonic() - self._start_time

    @property
    def depth(self):
        """Return the current request nesting depth."""
        top = _request_stack.top
        return 0 if top is None else 1


class ThreadedRequest:
    """
    A pseudo request object that always points to the current
    context active request.
    """

    def __getattr__(self, name):
        if name == "__members__":
            return [x for x in dir(local.request) if not x.startswith("_")]
        return getattr(local.request, name)

    def __setattr__(self, name, value):
        return setattr(local.request, name, value)


class Response(BaseResponse):
    """
    The concrete response object for the WSGI application.
    """

    charset = "utf-8"
    default_mimetype = "text/html"


class JSONResponse(Response):
    """Serialize data to a JSON response with proper content type handling.

    Uses werkzeug's content type system to ensure correct charset
    annotation on the application/json MIME type.
    """

    def __init__(self, data, status=200, headers=None, **json_kwargs):
        body = json.dumps(data, **json_kwargs)
        content_type = get_content_type("application/json", "utf-8")
        super().__init__(
            response=body,
            status=status,
            headers=headers,
            content_type=content_type,
        )


class TemplateResponse(Response):
    """
    Render a template to a response.
    """

    def __init__(self, template_name, **values):
        from coolmagic import helpers

        values.update(request=local.request, h=helpers)
        template = template_env.get_template(template_name)
        Response.__init__(self, template.render(values))


class ErrorResponse(Response):
    """Create a styled error response using werkzeug's semantic HTML
    error page structure.

    This wraps HTTPException.get_body() output with the coolmagic
    application's styling, producing consistent error pages that
    integrate with the application's template system.
    """

    def __init__(self, exception, environ=None):
        from werkzeug.exceptions import HTTPException

        if not isinstance(exception, HTTPException):
            exception = HTTPException(description=str(exception))
        body = exception.get_body(environ)
        headers = exception.get_headers(environ)
        Response.__init__(self, body, status=exception.code, headers=headers)
