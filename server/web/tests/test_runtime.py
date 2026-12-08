"""Container runtime helpers: TIME_ZONE from TZ, health-check log filter."""

import os
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from pagermon import settings as pm_settings
from pagermon.gunicorn_logging import AccessLogger, is_local_health_check


def tz(value):
    env = {k: v for k, v in os.environ.items() if k != 'TZ'}
    if value is not None:
        env['TZ'] = value
    with mock.patch.dict(os.environ, env, clear=True), \
            mock.patch('sys.stderr'):
        return pm_settings._time_zone()


class TimeZoneTests(SimpleTestCase):

    def test_iana_name_used(self):
        self.assertEqual(tz('Australia/Sydney'), 'Australia/Sydney')

    def test_leading_colon_stripped(self):
        self.assertEqual(tz(':Australia/Sydney'), 'Australia/Sydney')

    def test_unset_or_empty_is_utc(self):
        self.assertEqual(tz(None), 'UTC')
        self.assertEqual(tz(''), 'UTC')

    def test_invalid_falls_back_to_utc(self):
        for bad in ('Mars/Olympus', 'AEST-10', '/etc/localtime',
                    '../../etc/passwd'):
            self.assertEqual(tz(bad), 'UTC', bad)


def resp(status):
    return SimpleNamespace(status=status)


class HealthCheckFilterTests(SimpleTestCase):

    def env(self, path='/healthz', addr='127.0.0.1'):
        return {'PATH_INFO': path, 'REMOTE_ADDR': addr}

    def test_local_ok_check_is_skipped(self):
        self.assertTrue(is_local_health_check(resp('200 OK'), self.env()))
        self.assertTrue(is_local_health_check(resp(200), self.env(addr='::1')))

    def test_failed_check_is_logged(self):
        self.assertFalse(is_local_health_check(resp('503 Service Unavailable'),
                                               self.env()))

    def test_remote_check_is_logged(self):
        self.assertFalse(is_local_health_check(resp('200 OK'),
                                               self.env(addr='192.168.1.5')))

    def test_other_paths_are_logged(self):
        for path in ('/', '/healthz/', '/api/messages'):
            self.assertFalse(is_local_health_check(resp('200 OK'),
                                                   self.env(path=path)))

    def test_access_calls_parent_only_when_not_skipped(self):
        logger = AccessLogger.__new__(AccessLogger)
        with mock.patch('gunicorn.glogging.Logger.access') as parent:
            logger.access(resp('200 OK'), None, self.env(), None)
            parent.assert_not_called()
            logger.access(resp('200 OK'), None, self.env(path='/'), None)
            parent.assert_called_once()
