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
  function askAndSend(form, text) {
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
  }
  document.addEventListener('submit', function (event) {
    var form = event.target;
    var text = form.getAttribute('data-pm-confirm');
    if (!text || confirmed === form) { return; }
    event.preventDefault();
    askAndSend(form, text);
  }, true);

  // Send the selected rows with a second form (the table is in the
  // "Delete Selected" form).
  document.addEventListener('click', function (event) {
    var button = event.target.closest('[data-pm-send-selection]');
    if (!button) { return; }
    var form = document.querySelector(
      button.getAttribute('data-pm-send-selection'));
    var box = form.querySelector('[data-pm-selection]');
    box.textContent = '';
    all('[data-pm-select]:checked').forEach(function (selected) {
      var input = document.createElement('input');
      input.type = 'hidden';
      input.name = selected.name;
      input.value = selected.value;
      box.appendChild(input);
    });
    askAndSend(form, form.getAttribute('data-pm-confirm'));
  });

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

  // -- settings page ---------------------------------------------------------

  // Editable tables: add, remove selected, move up/down (D: arrows).
  all('[data-pm-rows]').forEach(function (table) {
    var prefix = table.getAttribute('data-pm-rows');
    var body = table.querySelector('tbody');
    var template = document.getElementById('pm-' + prefix + '-template');
    table.addEventListener('click', function (event) {
      var button = event.target.closest('button');
      if (!button) { return; }
      if (button.hasAttribute('data-pm-add-row')) {
        body.appendChild(template.content.firstElementChild.cloneNode(true));
      } else if (button.hasAttribute('data-pm-remove-rows')) {
        all('[data-pm-row-select]:checked', body).forEach(function (box) {
          var row = box.closest('tr');
          row.parentNode.removeChild(row);
        });
      } else if (button.hasAttribute('data-pm-move')) {
        var row = button.closest('tr');
        if (button.getAttribute('data-pm-move') === '-1') {
          if (row.previousElementSibling) {
            body.insertBefore(row, row.previousElementSibling);
          }
        } else if (row.nextElementSibling) {
          body.insertBefore(row.nextElementSibling, row);
        }
        button.focus();
      }
    });
  });

  // Number the table rows in their shown order before sending.
  document.addEventListener('submit', function (event) {
    var form = event.target;
    if (!form.hasAttribute('data-pm-renumber')) { return; }
    all('[data-pm-rows]', form).forEach(function (table) {
      var prefix = table.getAttribute('data-pm-rows');
      all('tbody tr', table).forEach(function (row, index) {
        all('[name]', row).forEach(function (input) {
          input.name = input.name.replace(
            new RegExp('^' + prefix + '-[^-]+-'), prefix + '-' + index + '-');
        });
      });
    });
  }, true);

  all('[data-pm-select-all]').forEach(function (input) {
    input.addEventListener('focus', function () { input.select(); });
  });

  var previewButton = document.getElementById('pm-preview-button');
  if (previewButton) {
    previewButton.addEventListener('click', function () {
      var form = previewButton.closest('form');
      var body = new URLSearchParams();
      body.set('html', document.getElementById(
        'id_global__frontPopupContent').value);
      body.set('csrfmiddlewaretoken',
               form.querySelector('[name=csrfmiddlewaretoken]').value);
      fetch(previewButton.getAttribute('data-preview-url'), {
        method: 'POST', credentials: 'same-origin', body: body
      }).then(function (resp) { return resp.json(); })
        .then(function (data) {
          var box = document.getElementById('pm-preview');
          // Sanitised on the server (nh3); the CSP also blocks scripts.
          box.innerHTML = data.html;
          box.classList.remove('hidden');
        });
    });
  }

  // Plugin options show only when the plugin is enabled for this alias.
  function bindPluginSection(section) {
    var enable = section.querySelector('[data-pm-plugin-enable]') ||
      section.querySelector('input[type=checkbox]');
    function sync() {
      all('[data-pm-plugin-option]', section).forEach(function (row) {
        row.classList.toggle('hidden', !enable.checked);
      });
    }
    if (enable) {
      enable.addEventListener('change', sync);
      sync();
    }
  }
  all('[data-pm-plugin]').forEach(bindPluginSection);

  // Plugin copies (settings page). '+' clones the copy template of the
  // plugin. A new copy is posted as '<Name>-new<n>'; the server gives
  // it its number, so numbers here only keep the new copies apart.
  var newCopies = 0;
  document.addEventListener('click', function (event) {
    var add = event.target.closest('[data-pm-add-copy]');
    if (add) {
      var name = add.getAttribute('data-pm-add-copy');
      var template = document.getElementById('pm-copy-template-' + name);
      if (!template) { return; }
      newCopies += 1;
      var card = template.content.firstElementChild.cloneNode(true);
      all('[name], [id], [for]', card).forEach(function (el) {
        ['name', 'id', 'for'].forEach(function (attr) {
          if (el.hasAttribute(attr)) {
            el.setAttribute(attr,
              el.getAttribute(attr).replace('__N__', String(newCopies)));
          }
        });
      });
      var cards = all('[data-pm-plugin]').filter(function (el) {
        return el.getAttribute('data-pm-plugin') === name;
      });
      var last = cards[cards.length - 1];
      last.parentNode.insertBefore(card, last.nextSibling);
      bindPluginSection(card);
      var label = card.querySelector('input[type=text]');
      if (label) { label.focus(); }
      return;
    }
    var remove = event.target.closest('[data-pm-remove-copy]');
    if (remove) {
      var section = remove.closest('[data-pm-plugin]');
      section.parentNode.removeChild(section);
    }
  });

  // Ask before a save that deletes plugin copies.
  var settingsForm = document.getElementById('pm-settings-form');
  if (settingsForm) {
    settingsForm.addEventListener('change', function (event) {
      if (!event.target.matches('[data-pm-delete-copy]')) { return; }
      var count = all('[data-pm-delete-copy]:checked', settingsForm).length;
      if (count) {
        settingsForm.setAttribute('data-pm-confirm', count === 1 ?
          'Delete 1 plugin copy and its settings on all aliases? ' +
          'This cannot be undone.' :
          'Delete ' + count + ' plugin copies and their settings on all ' +
          'aliases? This cannot be undone.');
      } else {
        settingsForm.removeAttribute('data-pm-confirm');
      }
    });
  }
}());
