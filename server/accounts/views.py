"""Login, logout, profile, password and registration pages.

Plain HTML forms with CSRF tokens (legacy used JSON calls from
AngularJS). Login goes through django-axes (D8).
"""

from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from accounts.forms import LoginForm, PasswordForm, ProfileForm, RegisterForm
from accounts.models import User
from paging import settings_store
from web.views import page_context


def _render(request, template, title, **extra):
    context = page_context(request, title)
    context.update(extra)
    return render(request, template, context)


def _next_url(request, user):
    target = request.POST.get('next') or request.GET.get('next')
    if target and url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()},
            require_https=request.is_secure()):
        return target
    # Legacy: admins go to the admin pages, users to the messages.
    return '/admin' if user.role == User.ROLE_ADMIN else '/'


def lockout(request, original_response=None, credentials=None):
    """django-axes lockout page (legacy: HTTP 429, same message)."""
    response = _render(request, 'accounts/lockout.html', 'User')
    response.status_code = 429
    return response


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
def login_view(request):
    if request.user.is_authenticated:
        return redirect('/')
    form = LoginForm(request, data=request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.get_user()
        login(request, user)  # New session key: no session fixation.
        return redirect(_next_url(request, user))
    return _render(request, 'accounts/login.html', 'User', form=form,
                   next=request.GET.get('next', ''))


@require_http_methods(['GET', 'HEAD', 'POST'])
def logout_view(request):
    """POST signs out. GET shows a button (legacy used a GET link, which
    any other site could trigger; the menu link now posts a form)."""
    if request.method == 'POST':
        logout(request)
        return redirect('/')
    if not request.user.is_authenticated:
        return redirect('/')
    return _render(request, 'accounts/logout.html', 'Sign Out')


@never_cache
@login_required
@require_http_methods(['GET', 'HEAD', 'POST'])
def profile_view(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == 'POST':
        if form.is_valid():
            form.save()
            messages.success(request, 'User saved!')
            return redirect('/auth/profile')
        messages.error(request, 'Error saving user')
    return _render(request, 'accounts/profile.html', 'User', form=form)


@never_cache
@login_required
@require_http_methods(['GET', 'HEAD', 'POST'])
def password_view(request):
    form = PasswordForm(request.user, request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        update_session_auth_hash(request, user)  # Other sessions end.
        messages.success(request, 'Password changed')
        return redirect('/')
    return _render(request, 'accounts/password.html', 'User - Reset Password',
                   form=form)


@never_cache
@require_http_methods(['GET', 'HEAD', 'POST'])
def register_view(request):
    if not settings_store.get('auth.registration') or \
            request.user.is_authenticated:
        return redirect('/')
    form = RegisterForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        login(request, user,
              backend='django.contrib.auth.backends.ModelBackend')
        return redirect('/')
    return _render(request, 'accounts/register.html', 'Registration',
                   form=form)
