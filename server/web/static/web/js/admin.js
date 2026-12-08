/*
 * Admin pages: table filter, row links, selection, confirm dialogs,
 * modals, icon picker, alias templates, colour sample, plugin options.
 * Replaces the AngularJS admin controllers (legacy admin.main.js).
 * Values are set with textContent / element.style only.
 */
(function () {
  'use strict';

  var PM = window.PM;

  function all(selector, root) {
    return Array.prototype.slice.call(
      (root || document).querySelectorAll(selector));
  }

  // Colours from the database: element.style is allowed by the CSP and
  // ignores values that are not valid CSS colours.
  all('[data-pm-bg]').forEach(function (el) {
    el.style.backgroundColor = el.getAttribute('data-pm-bg');
  });
  all('[data-pm-fg]').forEach(function (el) {
    el.style.color = el.getAttribute('data-pm-fg');
  });

  // Client-side table filter (legacy "| filter: search").
  all('[data-pm-filter]').forEach(function (input) {
    var table = document.querySelector(input.getAttribute('data-pm-filter'));
    input.addEventListener('input', function () {
      var term = input.value.toLowerCase();
      all('tbody tr', table).forEach(function (row) {
        row.classList.toggle('hidden',
          term !== '' && row.textContent.toLowerCase().indexOf(term) < 0);
      });
    });
  });

  // Row links.
  document.addEventListener('click', function (event) {
    var cell = event.target.closest('[data-pm-href]');
    if (cell && !event.target.closest('input, a, button')) {
      window.location.href = cell.getAttribute('data-pm-href');
    }
  });

  // "Delete Selected" is enabled only when a row is selected.
  function syncSelection() {
    var any = all('[data-pm-select]').some(function (box) {
      return box.checked;
    });
    all('[data-pm-needs-selection]').forEach(function (button) {
      button.disabled = !any;
    });
  }
  document.addEventListener('change', function (event) {
    if (event.target.matches('[data-pm-select]')) { syncSelection(); }
  });
  syncSelection();

  // Modals.
  var hideFns = {};
  function openModal(selector) {
    var modal = document.querySelector(selector);
    if (modal) {
      if (modal.parentNode !== document.body) {
        document.body.appendChild(modal);
      }
      hideFns[selector] = PM.showModal(modal);
    }
  }
  function closeModal(selector) {
    if (hideFns[selector]) { hideFns[selector](); }
  }
  document.addEventListener('click', function (event) {
    var opener = event.target.closest('[data-pm-open]');
    if (opener) {
      event.preventDefault();
      openModal(opener.getAttribute('data-pm-open'));
    }
  });
  all('[data-pm-show-on-load]').forEach(function (modal) {
    openModal('#' + modal.id);
  });

  // Confirm before a destructive form is sent.
  var confirmed = null;
  document.addEventListener('submit', function (event) {
    var form = event.target;
    var text = form.getAttribute('data-pm-confirm');
    if (!text || confirmed === form) { return; }
    event.preventDefault();
    document.getElementById('pm-confirm-text').textContent = text;
    openModal('#pm-confirm-modal');
    var yes = document.getElementById('pm-confirm-yes');
    var fresh = yes.cloneNode(true);  // Drop earlier listeners.
    yes.parentNode.replaceChild(fresh, yes);
    fresh.addEventListener('click', function () {
      confirmed = form;
      closeModal('#pm-confirm-modal');
      form.submit();
    });
  }, true);

  // -- alias detail page ----------------------------------------------------

  var iconInput = document.getElementById('id_icon');
  var colourInput = document.getElementById('id_color');
  var preview = document.getElementById('pm-icon-preview');
  var sample = document.getElementById('pm-colour-sample');

  function safeIcon(name) {
    return String(name || '').replace(/[^a-z0-9-]/g, '') || 'question';
  }

  function updatePreview() {
    if (!preview) { return; }
    var colour = colourInput ? colourInput.value : '';
    preview.style.color = '';
    preview.style.color = colour || 'black';
    preview.lastElementChild.className =
      'fa fa-' + safeIcon(iconInput.value) + ' fa-stack-1x fa-inverse';
    if (sample) {
      sample.style.backgroundColor = '';
      sample.style.backgroundColor = colour;
    }
  }
  if (iconInput) {
    iconInput.addEventListener('input', updatePreview);
    if (colourInput) { colourInput.addEventListener('input', updatePreview); }
    updatePreview();
  }

  // Icon picker (legacy faHelperModal).
  var grid = document.getElementById('pm-icon-grid');
  var iconsLoaded = false;
  function loadIcons() {
    if (iconsLoaded || !grid) { return; }
    iconsLoaded = true;
    fetch(grid.getAttribute('data-icons-url'), {credentials: 'same-origin'})
      .then(function (resp) { return resp.json(); })
      .then(function (icons) {
        var fragment = document.createDocumentFragment();
        icons.forEach(function (name) {
          var block = document.createElement('div');
          block.className = 'faHelperBlock';
          block.title = name;
          block.setAttribute('data-icon', name);
          var i = document.createElement('i');
          i.className = 'faHelperIcon fas fa-' + safeIcon(name);
          block.appendChild(i);
          fragment.appendChild(block);
        });
        grid.appendChild(fragment);
      });
  }
  if (grid) {
    document.addEventListener('click', function (event) {
      if (event.target.closest('[data-pm-open="#pm-icon-modal"]')) {
        loadIcons();
      }
      var block = event.target.closest('.faHelperBlock');
      if (block) {
        iconInput.value = block.getAttribute('data-icon');
        updatePreview();
        closeModal('#pm-icon-modal');
      }
    });
    grid.addEventListener('mouseover', function (event) {
      var block = event.target.closest('.faHelperBlock');
      document.getElementById('pm-icon-name').textContent =
        block ? block.getAttribute('data-icon') : '';
    });
    document.getElementById('pm-icon-filter').addEventListener('input',
      function (event) {
        var term = event.target.value.toLowerCase();
        all('.faHelperBlock', grid).forEach(function (block) {
          block.classList.toggle('hidden',
            block.getAttribute('data-icon').indexOf(term) < 0);
        });
      });
  }

  // Alias templates (legacy aliasTemplateModal).
  document.addEventListener('click', function (event) {
    var row = event.target.closest('[data-pm-template]');
    if (!row) { return; }
    document.getElementById('id_agency').value =
      row.getAttribute('data-agency');
    iconInput.value = row.getAttribute('data-icon');
    colourInput.value = row.getAttribute('data-color');
    document.getElementById('id_ignore').checked =
      row.getAttribute('data-filter') === '1';
    updatePreview();
    closeModal('#pm-template-modal');
  });

  // Plugin options show only when the plugin is enabled for this alias.
  all('[data-pm-plugin]').forEach(function (section) {
    var enable = section.querySelector('input[type=checkbox]');
    function sync() {
      all('[data-pm-plugin-option]', section).forEach(function (row) {
        row.classList.toggle('hidden', !enable.checked);
      });
    }
    if (enable) {
      enable.addEventListener('change', sync);
      sync();
    }
  });
}());
