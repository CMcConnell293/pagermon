"""Forms for the login, profile, password and registration pages."""

from django import forms
from django.contrib.auth import password_validation
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm

from accounts.models import User


class BootstrapMixin(object):
    """Give every input the Bootstrap 3 'form-control' class."""

    def style_fields(self):
        for field in self.fields.values():
            field.widget.attrs.setdefault('class', 'form-control')


class LoginForm(BootstrapMixin, AuthenticationForm):
    error_messages = {
        # One message for every failure, also for a disabled user, so the
        # page does not show which usernames exist.
        'invalid_login': 'Check Details and try again',
        'inactive': 'Check Details and try again',
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.style_fields()


class ProfileForm(BootstrapMixin, forms.ModelForm):
    """Legacy profile: given name (required), surname, email."""

    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email']
        labels = {'first_name': 'Given Name', 'last_name': 'Surname',
                  'email': 'Email Address'}
        error_messages = {
            'email': {'unique': 'Email already exists!'},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['first_name'].required = True
        self.style_fields()


class PasswordForm(BootstrapMixin, PasswordChangeForm):
    """Legacy reset page asked only for the new password twice. The
    current password is now required too, so a stolen session cannot
    take over the account."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['old_password'].label = 'Current Password:'
        self.fields['new_password1'].label = 'Password:'
        self.fields['new_password2'].label = 'Confirm Password:'
        self.fields['new_password1'].help_text = ''
        self.error_messages['password_mismatch'] = 'Passwords do not match!'
        self.style_fields()


class RegisterForm(BootstrapMixin, forms.ModelForm):
    password = forms.CharField(label='Password', widget=forms.PasswordInput,
                               strip=False)

    class Meta:
        model = User
        fields = ['username', 'first_name', 'last_name', 'email']
        labels = {'first_name': 'Given Name', 'last_name': 'Surname',
                  'email': 'Email Address'}
        error_messages = {
            'username': {'unique': 'Username already exists!'},
            'email': {'unique': 'Email already exists!'},
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['first_name'].required = True
        self.fields['email'].required = True
        self.style_fields()

    def clean_username(self):
        username = self.cleaned_data['username']
        if len(username) < 6:
            raise forms.ValidationError('Minimum Length - 6 Characters')
        return username

    def clean_password(self):
        password = self.cleaned_data['password']
        candidate = User(username=self.cleaned_data.get('username', ''),
                         email=self.cleaned_data.get('email', ''),
                         first_name=self.cleaned_data.get('first_name', ''))
        password_validation.validate_password(password, candidate)
        return password

    def save(self, commit=True):
        user = super().save(commit=False)
        user.role = User.ROLE_USER
        user.is_active = True
        user.set_password(self.cleaned_data['password'])
        if commit:
            user.save()
        return user
