import bcrypt
from axes.models import AccessAttempt
from django.contrib.sessions.models import Session
from django.test import Client, TestCase

from accounts.models import User
from paging import settings_store

PASSWORD = 'a-long-test-password'


def make_user(username, role='user', active=True, password=PASSWORD):
    user = User(username=username, email=username + '@example.com',
                role=role, is_active=active, first_name='Given')
    user.set_password(password)
    user.save()
    return user


class LoginTests(TestCase):

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)

    def csrf(self, path='/auth/login'):
        self.client.get(path)
        return self.client.cookies['csrftoken'].value

    def post_login(self, username, password, **extra):
        data = dict({'username': username, 'password': password,
                     'csrfmiddlewaretoken': self.csrf()}, **extra)
        return self.client.post('/auth/login', data)

    def test_login_redirects_by_role(self):
        make_user('admin1', role='admin')
        make_user('user1')
        resp = self.post_login('admin1', PASSWORD)
        self.assertEqual((resp.status_code, resp['Location']),
                         (302, '/admin'))
        self.client.post('/auth/logout', {'csrfmiddlewaretoken':
                                          self.client.cookies['csrftoken']
                                          .value})
        resp = self.post_login('user1', PASSWORD)
        self.assertEqual(resp['Location'], '/')

    def test_login_needs_csrf(self):
        make_user('user1')
        resp = self.client.post('/auth/login', {'username': 'user1',
                                                'password': PASSWORD})
        self.assertEqual(resp.status_code, 403)

    def test_safe_next_only(self):
        make_user('user1')
        resp = self.post_login('user1', PASSWORD, next='/auth/profile')
        self.assertEqual(resp['Location'], '/auth/profile')
        self.client.logout()
        resp = self.post_login('user1', PASSWORD,
                               next='https://evil.example/')
        self.assertEqual(resp['Location'], '/')

    def test_same_message_for_wrong_password_and_disabled(self):
        make_user('off1', active=False)
        make_user('user1')
        for name, password in (('user1', 'wrong'), ('off1', PASSWORD),
                               ('nobody', 'x')):
            resp = self.post_login(name, password)
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, 'Login Error: Check Details and try '
                                      'again')

    def test_session_key_changes_at_login(self):
        make_user('user1')
        self.csrf()
        self.client.session.save()
        before = self.client.session.session_key
        self.post_login('user1', PASSWORD)
        self.assertNotEqual(self.client.session.session_key, before)

    def test_lockout_after_five_failures(self):
        make_user('user1')
        for _ in range(5):
            self.post_login('user1', 'wrong')
        resp = self.post_login('user1', PASSWORD)
        self.assertEqual(resp.status_code, 429)
        self.assertContains(resp, 'Too many attempts', status_code=429)
        # Another username from the same address is not locked.
        make_user('user2')
        self.assertEqual(self.post_login('user2', PASSWORD).status_code,
                         302)
        AccessAttempt.objects.all().delete()

    def test_legacy_bcrypt_user_can_log_in(self):
        user = make_user('legacy1')
        legacy = bcrypt.hashpw(b'old-legacy-pass',
                               bcrypt.gensalt(8, b'2a'))
        user.password = 'bcrypt$' + legacy.decode()
        user.save()
        resp = self.post_login('legacy1', 'old-legacy-pass')
        self.assertEqual(resp.status_code, 302)
        user.refresh_from_db()
        self.assertTrue(user.password.startswith('pbkdf2_sha256$'))


class LogoutTests(TestCase):

    def test_get_does_not_log_out(self):
        client = Client()
        client.force_login(make_user('user1'))
        resp = client.get('/auth/logout')
        self.assertContains(resp, 'Sign Out')
        self.assertEqual(Session.objects.count(), 1)
        client.post('/auth/logout')
        self.assertEqual(Session.objects.count(), 0)

    def test_menu_has_post_form(self):
        client = Client()
        client.force_login(make_user('user1'))
        html = client.get('/').content.decode()
        self.assertIn('id="pm-logout-form"', html)
        self.assertIn('data-pm-logout', html)


class ProfileTests(TestCase):

    def setUp(self):
        self.client = Client()
        self.user = make_user('user1')
        self.client.force_login(self.user)

    def test_login_required(self):
        resp = Client().get('/auth/profile')
        self.assertEqual(resp['Location'], '/auth/login?next=/auth/profile')

    def test_save(self):
        resp = self.client.post('/auth/profile', {
            'first_name': 'New', 'last_name': 'Name',
            'email': 'new@example.com', 'username': 'hacker',
            'role': 'admin'})
        self.assertEqual(resp.status_code, 302)
        self.user.refresh_from_db()
        self.assertEqual((self.user.first_name, self.user.email,
                          self.user.username, self.user.role),
                         ('New', 'new@example.com', 'user1', 'user'))
        page = self.client.get('/auth/profile')
        self.assertContains(page, 'User saved!')

    def test_duplicate_email_and_required(self):
        make_user('other1')
        resp = self.client.post('/auth/profile', {
            'first_name': '', 'email': 'other1@example.com'})
        self.assertContains(resp, 'Email already exists!')
        self.assertContains(resp, 'has-error')

    def test_html_in_names_is_escaped(self):
        self.client.post('/auth/profile', {
            'first_name': '<script>x</script>', 'email': 'a@example.com'})
        html = self.client.get('/auth/profile').content.decode()
        self.assertNotIn('<script>x</script>', html)


class PasswordTests(TestCase):

    def setUp(self):
        self.client = Client()
        self.user = make_user('user1')
        self.client.force_login(self.user)

    def test_change_needs_current_password(self):
        resp = self.client.post('/auth/reset', {
            'old_password': 'wrong', 'new_password1': 'b-new-long-pass-1',
            'new_password2': 'b-new-long-pass-1'})
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post('/auth/reset', {
            'old_password': PASSWORD, 'new_password1': 'b-new-long-pass-1',
            'new_password2': 'b-new-long-pass-1'})
        self.assertEqual(resp['Location'], '/')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('b-new-long-pass-1'))
        # This session stays signed in.
        self.assertEqual(self.client.get('/auth/profile').status_code, 200)

    def test_mismatch_and_weak(self):
        resp = self.client.post('/auth/reset', {
            'old_password': PASSWORD, 'new_password1': 'b-new-long-pass-1',
            'new_password2': 'b-new-long-pass-2'})
        self.assertContains(resp, 'Passwords do not match!')
        resp = self.client.post('/auth/reset', {
            'old_password': PASSWORD, 'new_password1': 'password',
            'new_password2': 'password'})
        self.assertContains(resp, 'too common')

    def test_other_sessions_end(self):
        other = Client()
        other.force_login(self.user)
        self.client.post('/auth/reset', {
            'old_password': PASSWORD, 'new_password1': 'b-new-long-pass-1',
            'new_password2': 'b-new-long-pass-1'})
        self.assertEqual(other.get('/auth/profile').status_code, 302)


class RegisterTests(TestCase):

    def form(self, **extra):
        return dict({'username': 'newuser', 'first_name': 'N',
                     'last_name': '', 'email': 'n@example.com',
                     'password': 'b-new-long-pass-1'}, **extra)

    def test_closed_by_default(self):
        resp = self.client.post('/auth/register', self.form())
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(User.objects.filter(username='newuser').exists())

    def test_register_creates_plain_user(self):
        settings_store.set_value('auth.registration', True)
        resp = self.client.post('/auth/register',
                                self.form(role='admin', is_staff='on'))
        self.assertEqual(resp['Location'], '/')
        user = User.objects.get(username='newuser')
        self.assertEqual((user.role, user.is_active, user.is_staff),
                         ('user', True, False))

    def test_register_errors(self):
        settings_store.set_value('auth.registration', True)
        make_user('taken1')
        resp = self.client.post('/auth/register', self.form(
            username='taken1', email='taken1@example.com'))
        self.assertContains(resp, 'Username already exists!')
        self.assertContains(resp, 'Email already exists!')
        resp = self.client.post('/auth/register', self.form(username='abc',
                                                            password='123'))
        self.assertContains(resp, 'Minimum Length - 6 Characters')
        self.assertContains(resp, 'too short')
