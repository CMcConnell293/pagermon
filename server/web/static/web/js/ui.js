/*
 * PagerMon UI helpers: navbar collapse, dropdowns, modal, navbar hide,
 * cookies. Replaces jQuery + Bootstrap 3 JS + jquery-cookie (legacy).
 * Uses the Bootstrap 3 CSS classes, so the look is the same.
 */
(function () {
  'use strict';

  var PM = window.PM = window.PM || {};

  PM.getCookie = function (name) {
    var parts = document.cookie ? document.cookie.split('; ') : [];
    for (var i = 0; i < parts.length; i++) {
      var eq = parts[i].indexOf('=');
      if (decodeURIComponent(parts[i].slice(0, eq)) === name) {
        return decodeURIComponent(parts[i].slice(eq + 1));
      }
    }
    return null;
  };

  PM.setCookie = function (name, value, days) {
    var expires = new Date(Date.now() + days * 864e5).toUTCString();
    document.cookie = encodeURIComponent(name) + '=' +
      encodeURIComponent(value) + '; expires=' + expires +
      '; path=/; SameSite=Lax';
  };

  function closeDropdowns(except) {
    var open = document.querySelectorAll('.dropdown.open');
    for (var i = 0; i < open.length; i++) {
      if (open[i] !== except) {
        open[i].classList.remove('open');
        var toggle = open[i].querySelector('[data-pm-dropdown]');
        if (toggle) { toggle.setAttribute('aria-expanded', 'false'); }
      }
    }
  }
  PM.closeDropdowns = closeDropdowns;

  document.addEventListener('click', function (event) {
    var toggle = event.target.closest('[data-pm-dropdown]');
    if (toggle) {
      event.preventDefault();
      var parent = toggle.closest('.dropdown');
      closeDropdowns(parent);
      var isOpen = parent.classList.toggle('open');
      toggle.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
      return;
    }
    if (!event.target.closest('.dropdown-menu')) {
      closeDropdowns(null);
    }
    var collapse = event.target.closest('[data-pm-collapse]');
    if (collapse) {
      var target = document.querySelector(
        collapse.getAttribute('data-pm-collapse'));
      if (target) { target.classList.toggle('in'); }
    }
  });

  // Sign Out link posts a form (CSRF-safe); GET shows a button page.
  document.addEventListener('click', function (event) {
    var link = event.target.closest('[data-pm-logout]');
    var form = document.getElementById('pm-logout-form');
    if (link && form) {
      event.preventDefault();
      form.submit();
    }
    var close = event.target.closest('[data-pm-close-alert]');
    if (close) {
      var alert = close.closest('.alert');
      if (alert && alert.parentNode) { alert.parentNode.removeChild(alert); }
    }
  });

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') { closeDropdowns(null); }
  });

  // Modal (Bootstrap 3 markup).
  PM.showModal = function (modal) {
    var backdrop = document.createElement('div');
    backdrop.className = 'modal-backdrop fade in';
    document.body.appendChild(backdrop);
    document.body.classList.add('modal-open');
    modal.style.display = 'block';
    modal.classList.add('in');
    modal.setAttribute('aria-hidden', 'false');

    function hide() {
      modal.classList.remove('in');
      modal.style.display = 'none';
      modal.setAttribute('aria-hidden', 'true');
      document.body.classList.remove('modal-open');
      if (backdrop.parentNode) { backdrop.parentNode.removeChild(backdrop); }
    }
    var buttons = modal.querySelectorAll('[data-pm-dismiss]');
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].addEventListener('click', hide);
    }
    modal.addEventListener('click', function (event) {
      if (event.target === modal) { hide(); }
    });
    return hide;
  };

  document.addEventListener('DOMContentLoaded', function () {
    // Success alerts close after 3 s (legacy $timeout 3000).
    var autohide = document.querySelectorAll('[data-pm-autohide]');
    for (var i = 0; i < autohide.length; i++) {
      (function (alert) {
        window.setTimeout(function () {
          if (alert.parentNode) { alert.parentNode.removeChild(alert); }
        }, 3000);
      }(autohide[i]));
    }

    // Navbar hide/show triangle.
    var navToggle = document.getElementById('pm-nav-toggle');
    if (navToggle) {
      navToggle.parentNode.addEventListener('click', function (event) {
        event.preventDefault();
        var hidden = document.body.classList.toggle('pm-nav-hidden');
        navToggle.classList.toggle('isDown', !hidden);
      });
    }

    // Front-page popup: once per 183 days after "Close" (legacy cookie).
    var modal = document.getElementById('discModal');
    if (modal && PM.getCookie('modal_cookie') === null) {
      var remember = modal.querySelector('[data-pm-remember]');
      if (remember) {
        remember.addEventListener('click', function () {
          PM.setCookie('modal_cookie', 'true', 183);
        });
      }
      document.body.appendChild(modal);
      window.setTimeout(function () { PM.showModal(modal); }, 3000);
    }
  });
}());
