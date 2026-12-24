/* Legacy Hermes web-dashboard tab for hermes-timecapsule (v0.2.0).
 * Self-contained ESM module registered on window.__HERMES_PLUGIN_SDK__.
 * Retained during the hermes dashboard deprecation window alongside desktop/plugin.js.
 *
 * Security invariants:
 *   - Sealed, grace, and pending-deletion capsules display metadata only.
 *   - Disallowed actions are omitted, not disabled.
 *   - Local datetime-local values are converted to UTC ISO 8601 before POST /seal.
 *   - Passphrases are sent only in POST JSON bodies and never persisted in DOM/storage.
 */

(function registerTimeCapsuleTab() {
  const sdk = window.__HERMES_PLUGIN_SDK__;
  if (!sdk || typeof sdk.registerTab !== 'function') return;

  const API_BASE = '/api/plugins/timecapsule';

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === 'className') node.className = v;
        else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2).toLowerCase(), v);
        else node.setAttribute(k, String(v));
      }
    }
    if (Array.isArray(children)) {
      for (const child of children) {
        if (child === null || child === undefined || child === false) continue;
        node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
      }
    } else if (typeof children === 'string') {
      node.textContent = children;
    } else if (children instanceof Node) {
      node.appendChild(children);
    }
    return node;
  }

  async function api(path, opts) {
    const res = await fetch(`${API_BASE}${path}`, {
      headers: { 'Content-Type': 'application/json' },
      ...opts,
    });
    const data = await res.json();
    if (data && data.ok === false) throw new Error(data.error || 'Request failed');
    return data;
  }

  function fmtUtc(iso) {
    if (!iso) return '—';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString(undefined, {
      year: 'numeric',
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      timeZoneName: 'short',
    });
  }

  function progressRatio(startIso, endIso) {
    if (!startIso || !endIso) return null;
    const s = new Date(startIso).getTime();
    const e = new Date(endIso).getTime();
    if (Number.isNaN(s) || Number.isNaN(e) || e <= s) return null;
    return Math.max(0, Math.min(100, Math.round(((Date.now() - s) / (e - s)) * 100)));
  }

  function conditionSummary(cap) {
    const c = cap.condition || {};
    if (c.type === 'date') return `Opens ${fmtUtc(c.date)}`;
    if (c.type === 'silence') return `Opens after ${c.days}d of silence`;
    if (c.type === 'manual') return cap.sealed_by ? `Manual release by ${cap.sealed_by}` : 'Manual release';
    return 'Unknown';
  }

  function defaultLocalDatetime() {
    const d = new Date(Date.now() + 7 * 86400 * 1000);
    const pad = n => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function mount(container) {
    const state = {
      status: null,
      capsules: [],
      filter: 'all',
      selectedId: null,
      detail: null,
      composerOpen: false,
      notice: '',
      error: '',
    };

    const root = el('div', { className: 'tc-root' });
    container.innerHTML = '';
    container.appendChild(root);

    async function refresh() {
      state.error = '';
      try {
        const [st, list] = await Promise.all([api('/status'), api('/capsules')]);
        state.status = st;
        state.capsules = list.capsules || [];
      } catch (err) {
        state.error = err.message || 'Unable to load Time Capsule vault.';
      }
      render();
    }

    async function inspect(id) {
      state.selectedId = id;
      state.detail = null;
      state.error = '';
      render();
      try {
        state.detail = await api(`/capsules/${encodeURIComponent(id)}`);
      } catch (err) {
        state.error = err.message || 'Inspection failed.';
      }
      render();
    }

    function renderGraceLadder(cap) {
      const idx = cap.status === 'open' ? 2 : cap.status === 'grace' ? 1 : 0;
      const labels = ['Sealed', `Grace (${cap.grace_days ?? 3}d)`, 'Open'];
      return el(
        'div',
        { className: 'tc-ladder' },
        labels.map((label, i) =>
          el('span', { className: `tc-step ${i <= idx ? 'tc-step-active' : ''}` }, [
            el('span', { className: 'tc-dot' }),
            label,
          ]),
        ),
      );
    }

    function renderComposer() {
      const msg = el('textarea', { className: 'tc-input', rows: '4', placeholder: 'Message to seal (encrypted at rest)...', required: 'true' });
      const label = el('input', { className: 'tc-input', type: 'text', placeholder: 'Public label (optional)', maxlength: '100' });
      const author = el('input', { className: 'tc-input', type: 'text', placeholder: 'Author / sealer name (optional)' });
      const cond = el('select', { className: 'tc-input' }, [
        el('option', { value: 'date' }, 'Release on Date'),
        el('option', { value: 'silence' }, 'Release after Silence'),
        el('option', { value: 'manual' }, 'Manual Release Only'),
      ]);
      const dateInput = el('input', { className: 'tc-input', type: 'datetime-local', value: defaultLocalDatetime() });
      const silenceInput = el('input', { className: 'tc-input', type: 'number', min: '1', max: '365', value: '30', placeholder: 'Silence days' });
      const graceInput = el('input', { className: 'tc-input', type: 'number', min: '0', max: '30', value: '3', title: 'Grace days' });
      const delInput = el('input', { className: 'tc-input', type: 'number', min: '1', max: '30', value: '7', title: 'Delete countdown days' });
      const tagsInput = el('input', { className: 'tc-input', type: 'text', placeholder: 'Tags, comma-separated (optional)' });
      const passInput = el('input', { className: 'tc-input', type: 'password', placeholder: 'Optional passphrase (never stored)' });

      const condSlot = el('div', {}, [dateInput]);
      cond.addEventListener('change', () => {
        condSlot.innerHTML = '';
        if (cond.value === 'date') condSlot.appendChild(dateInput);
        else if (cond.value === 'silence') condSlot.appendChild(silenceInput);
        else condSlot.appendChild(el('span', { className: 'tc-muted' }, 'Only the sealer can release.'));
      });

      const form = el('form', { className: 'tc-composer' }, [
        el('div', { className: 'tc-grid-2' }, [label, author]),
        msg,
        el('div', { className: 'tc-grid-4' }, [cond, condSlot, graceInput, delInput]),
        el('div', { className: 'tc-grid-2' }, [tagsInput, passInput]),
        el('div', { className: 'tc-actions' }, [
          el('button', { className: 'tc-btn tc-btn-primary', type: 'submit' }, 'Seal & Encrypt'),
        ]),
      ]);

      form.addEventListener('submit', async ev => {
        ev.preventDefault();
        try {
          const body = {
            message: msg.value,
            label: label.value.trim(),
            author: author.value.trim(),
            release_condition: cond.value,
            grace_days: Number(graceInput.value),
            delete_days: Number(delInput.value),
            tags: tagsInput.value.split(',').map(s => s.trim().toLowerCase()).filter(Boolean),
            passphrase: passInput.value || undefined,
          };
          if (cond.value === 'date') {
            const dt = new Date(dateInput.value);
            if (Number.isNaN(dt.getTime())) throw new Error('Invalid release date');
            body.release_date = dt.toISOString();
          } else if (cond.value === 'silence') {
            body.silence_days = Number(silenceInput.value);
          }
          const created = await api('/seal', { method: 'POST', body: JSON.stringify(body) });
          state.composerOpen = false;
          state.notice = `Sealed ${created.id} (${created.seal_mode} mode).`;
          await refresh();
          await inspect(created.id);
        } catch (err) {
          state.error = err.message || 'Sealing failed.';
          render();
        }
      });

      return form;
    }

    function renderDetail() {
      const d = state.detail;
      if (!state.selectedId) {
        return el('div', { className: 'tc-detail tc-muted' }, 'Select a capsule to inspect its seal metadata or decrypted contents.');
      }
      if (!d) return el('div', { className: 'tc-detail tc-muted' }, 'Loading…');

      let contentBlock;
      if (d.status !== 'open') {
        contentBlock = el('div', { className: 'tc-sealed-box' },
          d.status === 'grace'
            ? `In grace until ${fmtUtc(d.grace_ends_at)}. Content stays encrypted until grace completes.`
            : d.status === 'pending-deletion'
              ? `Scheduled for permanent deletion at ${fmtUtc(d.delete_after)}.`
              : 'Sealed. Content stays encrypted at rest until the release condition and grace period complete.');
      } else if (d.requires_passphrase) {
        const pInput = el('input', { className: 'tc-input', type: 'password', placeholder: 'Enter passphrase to decrypt' });
        const pBtn = el('button', {
          className: 'tc-btn tc-btn-primary',
          type: 'button',
          onClick: async () => {
            try {
              state.detail = await api(`/capsules/${encodeURIComponent(d.id)}/unlock`, {
                method: 'POST',
                body: JSON.stringify({ passphrase: pInput.value }),
              });
              state.error = '';
              render();
            } catch (err) {
              state.error = err.message || 'Unlock failed.';
              render();
            }
          },
        }, 'Decrypt');
        contentBlock = el('div', { className: 'tc-pass-box' }, [pInput, pBtn]);
      } else {
        contentBlock = el('pre', { className: 'tc-content' }, d.content || '');
      }

      const authorField = el('input', { className: 'tc-input tc-author-inline', type: 'text', placeholder: 'Sealer name (if required)' });
      const actionNodes = [];
      if ((d.status === 'sealed' && d.condition && d.condition.type === 'manual') || d.status === 'grace') {
        actionNodes.push(authorField);
      }
      if (d.status === 'sealed' && d.condition && d.condition.type === 'manual') {
        actionNodes.push(el('button', {
          className: 'tc-btn tc-btn-primary',
          type: 'button',
          onClick: async () => {
            try {
              await api(`/capsules/${encodeURIComponent(d.id)}/open`, {
                method: 'POST',
                body: JSON.stringify({ author: authorField.value.trim() }),
              });
              state.notice = `Updated ${d.id}.`;
            } catch (err) {
              state.notice = err.message;
            }
            await refresh();
            await inspect(d.id);
          },
        }, 'Release into Grace'));
      }
      if (d.status === 'grace') {
        actionNodes.push(el('button', {
          className: 'tc-btn tc-btn-primary',
          type: 'button',
          onClick: async () => {
            try {
              await api(`/capsules/${encodeURIComponent(d.id)}/reseal`, {
                method: 'POST',
                body: JSON.stringify({ author: authorField.value.trim() }),
              });
              state.notice = `Re-sealed ${d.id}.`;
              await refresh();
              await inspect(d.id);
            } catch (err) {
              state.error = err.message;
              render();
            }
          },
        }, 'Re-seal Capsule'));
      }
      if (d.status === 'pending-deletion') {
        actionNodes.push(el('button', {
          className: 'tc-btn tc-btn-primary',
          type: 'button',
          onClick: async () => {
            try {
              await api(`/capsules/${encodeURIComponent(d.id)}/restore`, { method: 'POST', body: '{}' });
              state.notice = `Restored ${d.id}.`;
              await refresh();
              await inspect(d.id);
            } catch (err) {
              state.error = err.message;
              render();
            }
          },
        }, 'Restore Capsule'));
      } else {
        actionNodes.push(el('button', {
          className: 'tc-btn',
          type: 'button',
          onClick: async () => {
            try {
              await api(`/capsules/${encodeURIComponent(d.id)}/delete`, { method: 'POST', body: '{}' });
              state.notice = `Scheduled deletion for ${d.id}.`;
              await refresh();
              await inspect(d.id);
            } catch (err) {
              state.error = err.message;
              render();
            }
          },
        }, 'Schedule Deletion'));
      }

      return el('div', { className: 'tc-detail' }, [
        el('div', { className: 'tc-row-between' }, [
          el('h2', { className: 'tc-h2' }, `${d.id}${d.label ? ` — ${d.label}` : ''}`),
          el('span', { className: `tc-badge tc-badge-${d.status}` }, d.status.toUpperCase()),
        ]),
        renderGraceLadder(d),
        el('div', { className: 'tc-meta-grid' }, [
          el('div', {}, `Condition: ${conditionSummary(d)}`),
          el('div', {}, `Seal mode: ${d.seal_mode || 'vault'}`),
          el('div', {}, `Sealed at: ${fmtUtc(d.sealed_at)}`),
          el('div', {}, `Sealed by: ${d.sealed_by || 'unspecified'}`),
        ]),
        contentBlock,
        el('div', { className: 'tc-actions' }, actionNodes),
      ]);
    }

    function render() {
      root.innerHTML = '';
      const st = state.status;
      const counts = (st && st.counts) || { sealed: 0, grace: 0, open: 0, 'pending-deletion': 0 };
      const clock = (st && st.clock) || {};

      root.appendChild(el('div', { className: 'tc-header' }, [
        el('div', {}, [
          el('h1', { className: 'tc-h1' }, 'Time Capsule Vault'),
          el('div', { className: 'tc-muted' }, st
            ? `Store v${st.version} · ${st.cipher} · key: ${st.key_source} · ${st.total_capsules} capsule(s)`
            : 'Encrypted messages for later — local-only.'),
        ]),
        el('div', { className: 'tc-actions' }, [
          el('button', {
            className: 'tc-btn tc-btn-primary',
            type: 'button',
            onClick: () => {
              state.composerOpen = !state.composerOpen;
              render();
            },
          }, state.composerOpen ? 'Close Composer' : '+ Seal Capsule'),
          el('button', { className: 'tc-btn', type: 'button', onClick: () => void refresh() }, 'Refresh'),
        ]),
      ]));

      if (clock.guard_active) {
        root.appendChild(el('div', { className: 'tc-banner tc-banner-warn' }, [
          el('span', {}, 'Clock-rollback guard active: time-gated releases are held until acknowledged.'),
          el('button', {
            className: 'tc-btn tc-btn-primary',
            type: 'button',
            onClick: async () => {
              await api('/clock/acknowledge', { method: 'POST', body: '{}' });
              state.notice = 'Clock-rollback hold cleared.';
              await refresh();
            },
          }, 'Acknowledge Rollback'),
        ]));
      }
      if (state.error) root.appendChild(el('div', { className: 'tc-banner tc-banner-err' }, state.error));
      if (state.notice) root.appendChild(el('div', { className: 'tc-banner' }, state.notice));
      if (state.composerOpen) root.appendChild(renderComposer());

      const filters = [
        ['all', `All (${state.capsules.length})`],
        ['sealed', `Sealed (${counts.sealed || 0})`],
        ['grace', `Grace (${counts.grace || 0})`],
        ['open', `Open (${counts.open || 0})`],
        ['pending-deletion', `Deleting (${counts['pending-deletion'] || 0})`],
        ['deletions', `Ledger (${(st && st.deletions ? st.deletions.length : 0)})`],
      ];
      root.appendChild(el('div', { className: 'tc-filters' }, filters.map(([key, lbl]) =>
        el('button', {
          className: `tc-btn ${state.filter === key ? 'tc-btn-primary' : ''}`,
          type: 'button',
          onClick: () => {
            state.filter = key;
            render();
          },
        }, lbl),
      )));

      const listCol = el('div', { className: 'tc-list' });
      if (state.filter === 'deletions') {
        const dels = (st && st.deletions) || [];
        if (!dels.length) listCol.appendChild(el('div', { className: 'tc-muted' }, 'No announced deletions recorded.'));
        for (const d of dels) {
          listCol.appendChild(el('div', { className: 'tc-card' }, [
            el('div', { className: 'tc-row-between' }, [
              el('strong', {}, `${d.id}${d.label ? ` · ${d.label}` : ''}`),
              el('span', { className: 'tc-muted' }, fmtUtc(d.deleted_at)),
            ]),
            el('div', { className: 'tc-muted' }, `${d.reason || 'deleted'} · ${d.was_opened ? 'was opened' : 'never opened'}`),
          ]));
        }
      } else {
        const items = state.filter === 'all' ? state.capsules : state.capsules.filter(c => c.status === state.filter);
        if (!items.length) listCol.appendChild(el('div', { className: 'tc-muted' }, 'No capsules in this view.'));
        for (const cap of items) {
          const pct = cap.status === 'grace'
            ? progressRatio(cap.grace_started_at, cap.grace_ends_at)
            : cap.status === 'pending-deletion'
              ? progressRatio(cap.pending_deletion_at, cap.delete_after)
              : cap.condition && cap.condition.type === 'date'
                ? progressRatio(cap.sealed_at, cap.condition.date)
                : null;
          const card = el('button', {
            type: 'button',
            className: `tc-card ${state.selectedId === cap.id ? 'tc-card-selected' : ''}`,
            onClick: () => void inspect(cap.id),
          }, [
            el('div', { className: 'tc-row-between' }, [
              el('strong', {}, `${cap.id}${cap.label ? ` · ${cap.label}` : ''}`),
              el('span', { className: `tc-badge tc-badge-${cap.status}` }, cap.status.toUpperCase()),
            ]),
            el('div', { className: 'tc-muted' }, conditionSummary(cap)),
            el('div', { className: 'tc-tags' }, [
              el('span', {}, cap.seal_mode === 'passphrase' ? 'Passphrase' : 'Vault'),
              ...(cap.tags || []).map(t => el('span', {}, `#${t}`)),
            ]),
            pct !== null ? el('div', { className: 'tc-bar' }, [el('div', { className: 'tc-bar-fill', style: `width:${pct}%` })]) : null,
          ]);
          listCol.appendChild(card);
        }
      }

      root.appendChild(el('div', { className: 'tc-split' }, [listCol, renderDetail()]));
    }

    void refresh();
  }

  sdk.registerTab({
    id: 'timecapsule',
    label: 'Time Capsule',
    icon: 'Clock',
    mount,
  });
})();
