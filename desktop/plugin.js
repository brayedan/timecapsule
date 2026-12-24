// Hermes Desktop & Webapp UI plugin for hermes-timecapsule (v0.2.0).
// Plain ESM, zero JSX, zero build step. Imports strictly from @hermes/plugin-sdk,
// react, and react/jsx-runtime. Uses theme CSS variables (var(--ui-*)) exclusively.

import {
  PALETTE_AREA,
  ROUTES_AREA,
  SIDEBAR_NAV_AREA,
  STATUSBAR_AREAS,
  host,
  useValue,
} from '@hermes/plugin-sdk'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ROUTE_PATH = '/timecapsule'

function fmtUtc(iso) {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return String(iso)
  return d.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZoneName: 'short',
  })
}

function fmtRelative(iso) {
  if (!iso) return ''
  const target = new Date(iso).getTime()
  if (Number.isNaN(target)) return ''
  const diffSec = Math.round((target - Date.now()) / 1000)
  const abs = Math.abs(diffSec)
  const units = [
    ['d', 86400],
    ['h', 3600],
    ['m', 60],
  ]
  let text = `${abs}s`
  for (const [label, secs] of units) {
    if (abs >= secs) {
      text = `${Math.floor(abs / secs)}${label}`
      break
    }
  }
  return diffSec >= 0 ? `in ${text}` : `${text} ago`
}

function progressRatio(startIso, endIso) {
  if (!startIso || !endIso) return null
  const s = new Date(startIso).getTime()
  const e = new Date(endIso).getTime()
  if (Number.isNaN(s) || Number.isNaN(e) || e <= s) return null
  const pct = ((Date.now() - s) / (e - s)) * 100
  return Math.max(0, Math.min(100, Math.round(pct)))
}

function conditionSummary(cap) {
  const c = cap.condition || {}
  if (c.type === 'date') return `Opens ${fmtUtc(c.date)} (${fmtRelative(c.date)})`
  if (c.type === 'silence') return `Opens after ${c.days}d of store silence`
  if (c.type === 'manual') return cap.sealed_by ? `Manual release by ${cap.sealed_by}` : 'Manual release'
  return 'Unknown condition'
}

function localInputToUtcIso(localValue) {
  if (!localValue) return null
  const dt = new Date(localValue)
  if (Number.isNaN(dt.getTime())) return null
  return dt.toISOString()
}

function defaultLocalDatetime() {
  const d = new Date(Date.now() + 7 * 86400 * 1000)
  const pad = n => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function downloadJson(filename, obj) {
  const blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function downloadBase64File(filename, mimeType, b64) {
  const bin = atob(b64)
  const bytes = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i)
  const blob = new Blob([bytes], { type: mimeType || 'application/octet-stream' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename || 'attachment.bin'
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function StatusBadge({ status }) {
  const map = {
    sealed: { label: 'SEALED', border: 'var(--ui-accent)', fg: 'var(--ui-accent)' },
    grace: { label: 'GRACE', border: 'var(--ui-text-primary)', fg: 'var(--ui-text-primary)' },
    open: { label: 'OPEN', border: 'var(--ui-stroke-secondary)', fg: 'var(--ui-text-secondary)' },
    'pending-deletion': { label: 'DELETING', border: 'var(--ui-text-tertiary)', fg: 'var(--ui-text-tertiary)' },
  }
  const style = map[status] || map.sealed
  return jsx('span', {
    style: {
      display: 'inline-flex',
      alignItems: 'center',
      padding: '2px 8px',
      borderRadius: '999px',
      fontSize: '11px',
      fontWeight: 600,
      letterSpacing: '0.04em',
      border: `1px solid ${style.border}`,
      color: style.fg,
    },
    children: style.label,
  })
}

function GraceLadder({ status, cap }) {
  const steps = [
    { key: 'sealed', label: 'Sealed' },
    { key: 'grace', label: `Grace (${cap.grace_days ?? 3}d)` },
    { key: 'open', label: 'Open' },
  ]
  const activeIdx = status === 'open' ? 2 : status === 'grace' ? 1 : 0
  return jsxs('div', {
    style: {
      display: 'flex',
      alignItems: 'center',
      gap: '6px',
      marginTop: '8px',
      fontSize: '11px',
      color: 'var(--ui-text-tertiary)',
    },
    children: steps.map((step, idx) =>
      jsxs(
        'span',
        {
          style: {
            display: 'inline-flex',
            alignItems: 'center',
            gap: '6px',
            color: idx <= activeIdx ? 'var(--ui-text-primary)' : 'var(--ui-text-quaternary)',
            fontWeight: idx === activeIdx ? 600 : 400,
          },
          children: [
            jsx('span', {
              style: {
                width: '7px',
                height: '7px',
                borderRadius: '50%',
                background: idx <= activeIdx ? 'var(--ui-accent)' : 'var(--ui-stroke-secondary)',
                display: 'inline-block',
              },
            }),
            step.label,
            idx < steps.length - 1 ? jsx('span', { style: { opacity: 0.45 }, children: '→' }) : null,
          ],
        },
        step.key,
      ),
    ),
  })
}

function ProgressBar({ pct }) {
  if (pct === null || pct === undefined) return null
  return jsx('div', {
    style: {
      height: '4px',
      width: '100%',
      borderRadius: '999px',
      background: 'var(--ui-stroke-secondary)',
      overflow: 'hidden',
      marginTop: '8px',
    },
    children: jsx('div', {
      style: {
        height: '100%',
        width: `${pct}%`,
        background: 'var(--ui-accent)',
        transition: 'width 0.3s ease',
      },
    }),
  })
}

function createStatusBarChip(ctx) {
  return function TimeCapsuleStatusChip() {
    const [summary, setSummary] = useState(null)

    useEffect(() => {
      let alive = true
      const pull = async () => {
        try {
          const st = await ctx.rest('/status')
          if (alive && st && st.counts) setSummary(st)
        } catch {
          // Backend may be disabled or offline; keep chip quiet.
        }
      }
      void pull()
      const stop = ctx.setInterval(pull, 30000)
      return () => {
        alive = false
        stop()
      }
    }, [])

    const counts = summary?.counts || {}
    const guard = Boolean(summary?.clock?.guard_active)
    const label = guard
      ? 'Vault: Clock Hold'
      : `Vault: ${counts.sealed ?? 0} sealed${counts.grace ? ` · ${counts.grace} grace` : ''}`

    return jsx('button', {
      type: 'button',
      onClick: () => host.navigate(ROUTE_PATH),
      title: 'Open Time Capsule Vault',
      style: {
        padding: '0 6px',
        fontSize: '11px',
        color: guard ? 'var(--ui-accent)' : 'var(--ui-text-tertiary)',
        background: 'transparent',
        border: 'none',
        cursor: 'pointer',
      },
      children: label,
    })
  }
}

function createVaultPage(ctx) {
  return function TimeCapsuleVaultPage() {
    const viewport = useValue(host.state.viewport)
    const [statusData, setStatusData] = useState(null)
    const [capsules, setCapsules] = useState([])
    const [loading, setLoading] = useState(true)
    const [error, setError] = useState('')
    const [filter, setFilter] = useState('all')
    const [selectedId, setSelectedId] = useState(null)
    const [detail, setDetail] = useState(null)
    const [detailLoading, setDetailLoading] = useState(false)
    const [unlockPass, setUnlockPass] = useState('')
    const [actionAuthor, setActionAuthor] = useState('')
    const [searchText, setSearchText] = useState('')
    const [searchResults, setSearchResults] = useState(null)
    const [showComposer, setShowComposer] = useState(false)
    const [showImport, setShowImport] = useState(false)
    const [importText, setImportText] = useState('')
    const [importPass, setImportPass] = useState('')

    // Composer fields
    const [formMessage, setFormMessage] = useState('')
    const [formLabel, setFormLabel] = useState('')
    const [formTags, setFormTags] = useState('')
    const [formCondition, setFormCondition] = useState('date')
    const [formDateLocal, setFormDateLocal] = useState(defaultLocalDatetime)
    const [formSilenceDays, setFormSilenceDays] = useState(30)
    const [formGraceDays, setFormGraceDays] = useState(3)
    const [formDeleteDays, setFormDeleteDays] = useState(7)
    const [formAuthor, setFormAuthor] = useState('')
    const [formPassphrase, setFormPassphrase] = useState('')
    const [formAttachments, setFormAttachments] = useState([])
    const [submitting, setSubmitting] = useState(false)

    const refresh = useCallback(async () => {
      setLoading(true)
      setError('')
      try {
        const [st, list] = await Promise.all([ctx.rest('/status'), ctx.rest('/capsules')])
        if (st && st.ok === false) throw new Error(st.error || 'Failed to read status')
        if (list && list.ok === false) throw new Error(list.error || 'Failed to list capsules')
        setStatusData(st)
        setCapsules(list.capsules || [])
      } catch (err) {
        setError(err?.message || 'Unable to reach Time Capsule backend. Confirm the plugin is enabled in config.yaml.')
      } finally {
        setLoading(false)
      }
    }, [])

    useEffect(() => {
      void refresh()
    }, [refresh])

    const inspectCapsule = useCallback(async id => {
      setSelectedId(id)
      setDetail(null)
      setUnlockPass('')
      setDetailLoading(true)
      try {
        const res = await ctx.rest(`/capsules/${encodeURIComponent(id)}`)
        if (res && res.ok === false) throw new Error(res.error || 'Inspection failed')
        setDetail(res)
      } catch (err) {
        host.notifyError(err, 'Failed to inspect capsule')
      } finally {
        setDetailLoading(false)
      }
    }, [])

    const handleUnlockPassphrase = async () => {
      if (!selectedId || !unlockPass) return
      try {
        const res = await ctx.rest(`/capsules/${encodeURIComponent(selectedId)}/unlock`, {
          method: 'POST',
          body: { passphrase: unlockPass },
        })
        if (res && res.ok === false) {
          host.notify({ kind: 'error', message: res.error || 'Wrong passphrase or tampered capsule' })
          return
        }
        setDetail(res)
        setUnlockPass('')
      } catch (err) {
        host.notifyError(err, 'Unlock failed')
      }
    }

    const handleAckClock = async () => {
      try {
        const res = await ctx.rest('/clock/acknowledge', { method: 'POST', body: {} })
        if (res && res.ok === false) throw new Error(res.error)
        host.notify({ kind: 'info', message: 'Clock-rollback hold acknowledged.' })
        await refresh()
      } catch (err) {
        host.notifyError(err, 'Could not acknowledge clock rollback')
      }
    }

    const handleOpenManual = async id => {
      try {
        const res = await ctx.rest(`/capsules/${encodeURIComponent(id)}/open`, {
          method: 'POST',
          body: { author: actionAuthor.trim() },
        })
        if (res && res.ok === false) {
          host.notify({ kind: 'info', message: res.error })
        } else {
          host.notify({ kind: 'info', message: `Opened ${id}.` })
        }
        await refresh()
        await inspectCapsule(id)
      } catch (err) {
        host.notifyError(err, 'Open request failed')
      }
    }

    const handleReseal = async id => {
      try {
        const res = await ctx.rest(`/capsules/${encodeURIComponent(id)}/reseal`, {
          method: 'POST',
          body: { author: actionAuthor.trim() },
        })
        if (res && res.ok === false) {
          host.notify({ kind: 'error', message: res.error })
          return
        }
        host.notify({ kind: 'info', message: `Re-sealed ${id}.` })
        await refresh()
        await inspectCapsule(id)
      } catch (err) {
        host.notifyError(err, 'Re-seal failed')
      }
    }

    const handleDelete = async id => {
      try {
        const res = await ctx.rest(`/capsules/${encodeURIComponent(id)}/delete`, {
          method: 'POST',
          body: {},
        })
        if (res && res.ok === false) {
          host.notify({ kind: 'error', message: res.error })
          return
        }
        host.notify({ kind: 'info', message: `${id} scheduled for announced deletion.` })
        await refresh()
        await inspectCapsule(id)
      } catch (err) {
        host.notifyError(err, 'Delete scheduling failed')
      }
    }

    const handleRestore = async id => {
      try {
        const res = await ctx.rest(`/capsules/${encodeURIComponent(id)}/restore`, {
          method: 'POST',
          body: {},
        })
        if (res && res.ok === false) {
          host.notify({ kind: 'error', message: res.error })
          return
        }
        host.notify({ kind: 'info', message: `Restored ${id} to sealed status.` })
        await refresh()
        await inspectCapsule(id)
      } catch (err) {
        host.notifyError(err, 'Restore failed')
      }
    }

    const handleExport = async capsuleId => {
      try {
        const res = await ctx.rest('/export', {
          method: 'POST',
          body: capsuleId ? { capsule_id: capsuleId } : {},
        })
        if (res && res.ok === false) {
          host.notify({ kind: 'error', message: res.error })
          return
        }
        const name = capsuleId ? `timecapsule-${capsuleId}.json` : 'timecapsule-open-export.json'
        downloadJson(name, res.bundle)
        host.notify({ kind: 'info', message: `Exported ${res.bundle.count} open capsule(s).` })
      } catch (err) {
        host.notifyError(err, 'Export failed')
      }
    }

    const handleImport = async () => {
      try {
        const parsed = JSON.parse(importText)
        const res = await ctx.rest('/import', {
          method: 'POST',
          body: { bundle: parsed, passphrase: importPass || undefined },
        })
        if (res && res.ok === false) {
          host.notify({ kind: 'error', message: res.error })
          return
        }
        host.notify({ kind: 'info', message: `Imported ${res.count} capsule(s).` })
        setImportText('')
        setImportPass('')
        setShowImport(false)
        await refresh()
      } catch (err) {
        host.notifyError(err, 'Import failed — check JSON bundle format')
      }
    }

    const handleSearchOpen = async ev => {
      ev.preventDefault()
      const q = searchText.trim()
      if (!q) {
        setSearchResults(null)
        return
      }
      try {
        const res = await ctx.rest(`/search?q=${encodeURIComponent(q)}`)
        if (res && res.ok === false) throw new Error(res.error)
        setSearchResults(res)
      } catch (err) {
        host.notifyError(err, 'Search failed')
      }
    }

    const handleFileSelect = ev => {
      const files = Array.from(ev.target.files || []).slice(0, 5)
      Promise.all(
        files.map(
          file =>
            new Promise((resolve, reject) => {
              const reader = new FileReader()
              reader.onload = () => {
                const dataUrl = String(reader.result || '')
                const b64 = dataUrl.includes(',') ? dataUrl.split(',')[1] : dataUrl
                resolve({
                  filename: file.name,
                  mime_type: file.type || 'application/octet-stream',
                  content_b64: b64,
                  size_bytes: file.size,
                })
              }
              reader.onerror = () => reject(new Error(`Failed reading ${file.name}`))
              reader.readAsDataURL(file)
            }),
        ),
      )
        .then(items => setFormAttachments(items))
        .catch(err => host.notifyError(err, 'Attachment read failed'))
    }

    const handleSealSubmit = async ev => {
      ev.preventDefault()
      setSubmitting(true)
      try {
        const body = {
          message: formMessage,
          label: formLabel.trim(),
          tags: formTags
            .split(',')
            .map(s => s.trim().toLowerCase())
            .filter(Boolean),
          release_condition: formCondition,
          grace_days: Number(formGraceDays),
          delete_days: Number(formDeleteDays),
          author: formAuthor.trim(),
          passphrase: formPassphrase || undefined,
          attachments: formAttachments.length ? formAttachments : undefined,
        }
        if (formCondition === 'date') {
          const utcIso = localInputToUtcIso(formDateLocal)
          if (!utcIso) throw new Error('Please choose a valid release date and time.')
          body.release_date = utcIso
        } else if (formCondition === 'silence') {
          body.silence_days = Number(formSilenceDays)
        }
        const res = await ctx.rest('/seal', { method: 'POST', body })
        if (res && res.ok === false) {
          host.notify({ kind: 'error', message: res.error })
          return
        }
        host.notify({ kind: 'info', message: `Sealed ${res.id} (${res.seal_mode} mode).` })
        setFormMessage('')
        setFormLabel('')
        setFormTags('')
        setFormPassphrase('')
        setFormAttachments([])
        setShowComposer(false)
        await refresh()
        await inspectCapsule(res.id)
      } catch (err) {
        host.notifyError(err, 'Sealing failed')
      } finally {
        setSubmitting(false)
      }
    }

    const visibleCapsules = useMemo(() => {
      if (filter === 'all' || filter === 'deletions') return capsules
      return capsules.filter(c => c.status === filter)
    }, [capsules, filter])

    const counts = statusData?.counts || { sealed: 0, grace: 0, open: 0, 'pending-deletion': 0 }
    const deletions = statusData?.deletions || []
    const clock = statusData?.clock || {}
    const isNarrow = Boolean(viewport?.narrow)

    const inputStyle = {
      width: '100%',
      padding: '7px 10px',
      borderRadius: '6px',
      border: '1px solid var(--ui-stroke-secondary)',
      background: 'transparent',
      color: 'var(--ui-text-primary)',
      fontSize: '13px',
      boxSizing: 'border-box',
    }
    const btnStyle = (primary = false) => ({
      padding: '6px 12px',
      borderRadius: '6px',
      border: `1px solid ${primary ? 'var(--ui-accent)' : 'var(--ui-stroke-secondary)'}`,
      background: primary ? 'var(--ui-accent)' : 'transparent',
      color: primary ? 'var(--ui-bg-primary, #fff)' : 'var(--ui-text-primary)',
      fontSize: '12px',
      fontWeight: 600,
      cursor: 'pointer',
    })

    return jsxs('div', {
      className: 'h-full',
      style: {
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
        padding: '16px 20px',
        gap: '14px',
        color: 'var(--ui-text-primary)',
        boxSizing: 'border-box',
      },
      children: [
        // Header bar
        jsxs('div', {
          style: {
            display: 'flex',
            flexWrap: 'wrap',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: '10px',
            borderBottom: '1px solid var(--ui-stroke-secondary)',
            paddingBottom: '12px',
          },
          children: [
            jsxs('div', {
              children: [
                jsx('h1', {
                  style: { margin: 0, fontSize: '18px', fontWeight: 700 },
                  children: 'Time Capsule Vault',
                }),
                jsx('div', {
                  style: { fontSize: '12px', color: 'var(--ui-text-tertiary)', marginTop: '2px' },
                  children: statusData
                    ? `Store v${statusData.version} · ${statusData.cipher} · key: ${statusData.key_source} · ${statusData.total_capsules} capsule(s)`
                    : 'Encrypted messages for later — local-only, zero network.',
                }),
              ],
            }),
            jsxs('div', {
              style: { display: 'flex', gap: '8px', flexWrap: 'wrap' },
              children: [
                jsx('button', {
                  type: 'button',
                  style: btnStyle(true),
                  onClick: () => {
                    setShowComposer(v => !v)
                    setShowImport(false)
                  },
                  children: showComposer ? 'Close Composer' : '+ Seal Capsule',
                }),
                jsx('button', {
                  type: 'button',
                  style: btnStyle(false),
                  onClick: () => void handleExport(null),
                  children: 'Export Open',
                }),
                jsx('button', {
                  type: 'button',
                  style: btnStyle(false),
                  onClick: () => {
                    setShowImport(v => !v)
                    setShowComposer(false)
                  },
                  children: 'Import Bundle',
                }),
                jsx('button', {
                  type: 'button',
                  style: btnStyle(false),
                  onClick: () => void refresh(),
                  children: 'Refresh',
                }),
              ],
            }),
          ],
        }),

        // Clock-rollback security banner
        clock.guard_active
          ? jsxs('div', {
              style: {
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: '12px',
                padding: '10px 14px',
                borderRadius: '8px',
                border: '1px solid var(--ui-accent)',
                fontSize: '12px',
              },
              children: [
                jsxs('div', {
                  children: [
                    jsx('strong', { children: 'Clock-rollback guard active: ' }),
                    'The system clock moved backward past the 5-minute tolerance. Date and silence releases are held until you acknowledge the rollback.',
                  ],
                }),
                jsx('button', {
                  type: 'button',
                  style: btnStyle(true),
                  onClick: () => void handleAckClock(),
                  children: 'Acknowledge Rollback',
                }),
              ],
            })
          : null,

        // Error banner
        error
          ? jsx('div', {
              style: {
                padding: '10px 14px',
                borderRadius: '8px',
                border: '1px solid var(--ui-stroke-secondary)',
                color: 'var(--ui-text-secondary)',
                fontSize: '13px',
              },
              children: error,
            })
          : null,

        // Seal composer drawer
        showComposer
          ? jsxs('form', {
              onSubmit: handleSealSubmit,
              style: {
                display: 'flex',
                flexDirection: 'column',
                gap: '10px',
                padding: '14px',
                borderRadius: '10px',
                border: '1px solid var(--ui-stroke-secondary)',
              },
              children: [
                jsx('div', {
                  style: { fontSize: '13px', fontWeight: 600 },
                  children: 'Seal a New Capsule',
                }),
                jsxs('div', {
                  style: { display: 'grid', gridTemplateColumns: isNarrow ? '1fr' : '1fr 1fr', gap: '10px' },
                  children: [
                    jsx('input', {
                      type: 'text',
                      placeholder: 'Public label (visible while sealed, optional)',
                      value: formLabel,
                      maxLength: 100,
                      onChange: e => setFormLabel(e.target.value),
                      style: inputStyle,
                    }),
                    jsx('input', {
                      type: 'text',
                      placeholder: 'Author / sealer name (optional, gates manual & re-seal)',
                      value: formAuthor,
                      onChange: e => setFormAuthor(e.target.value),
                      style: inputStyle,
                    }),
                  ],
                }),
                jsx('textarea', {
                  placeholder: 'Message to seal (encrypted at rest; never shown until open)...',
                  value: formMessage,
                  rows: 4,
                  required: true,
                  onChange: e => setFormMessage(e.target.value),
                  style: { ...inputStyle, resize: 'vertical', fontFamily: 'inherit' },
                }),
                jsxs('div', {
                  style: { display: 'grid', gridTemplateColumns: isNarrow ? '1fr' : 'repeat(4, 1fr)', gap: '10px' },
                  children: [
                    jsxs('select', {
                      value: formCondition,
                      onChange: e => setFormCondition(e.target.value),
                      style: inputStyle,
                      children: [
                        jsx('option', { value: 'date', children: 'Release on Date' }),
                        jsx('option', { value: 'silence', children: 'Release after Silence' }),
                        jsx('option', { value: 'manual', children: 'Manual Release Only' }),
                      ],
                    }),
                    formCondition === 'date'
                      ? jsx('input', {
                          type: 'datetime-local',
                          value: formDateLocal,
                          onChange: e => setFormDateLocal(e.target.value),
                          style: inputStyle,
                          title: 'Converted to UTC automatically before sealing',
                        })
                      : formCondition === 'silence'
                        ? jsx('input', {
                            type: 'number',
                            min: 1,
                            max: 365,
                            value: formSilenceDays,
                            onChange: e => setFormSilenceDays(e.target.value),
                            style: inputStyle,
                            placeholder: 'Silence days (1-365)',
                          })
                        : jsx('div', {
                            style: { fontSize: '12px', color: 'var(--ui-text-tertiary)', alignSelf: 'center' },
                            children: 'Only the sealer can release.',
                          }),
                    jsx('input', {
                      type: 'number',
                      min: 0,
                      max: 30,
                      value: formGraceDays,
                      onChange: e => setFormGraceDays(e.target.value),
                      style: inputStyle,
                      title: 'Grace period (days, 0-30)',
                      placeholder: 'Grace days',
                    }),
                    jsx('input', {
                      type: 'number',
                      min: 1,
                      max: 30,
                      value: formDeleteDays,
                      onChange: e => setFormDeleteDays(e.target.value),
                      style: inputStyle,
                      title: 'Deletion countdown (days, 1-30)',
                      placeholder: 'Delete days',
                    }),
                  ],
                }),
                jsxs('div', {
                  style: { display: 'grid', gridTemplateColumns: isNarrow ? '1fr' : '1fr 1fr', gap: '10px' },
                  children: [
                    jsx('input', {
                      type: 'text',
                      placeholder: 'Public tags, comma-separated (e.g. letter, 2027)',
                      value: formTags,
                      onChange: e => setFormTags(e.target.value),
                      style: inputStyle,
                    }),
                    jsx('input', {
                      type: 'password',
                      placeholder: 'Optional passphrase (never stored; strongest confidentiality)',
                      value: formPassphrase,
                      onChange: e => setFormPassphrase(e.target.value),
                      style: inputStyle,
                    }),
                  ],
                }),
                jsxs('div', {
                  style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '10px', flexWrap: 'wrap' },
                  children: [
                    jsxs('label', {
                      style: { fontSize: '12px', color: 'var(--ui-text-secondary)', cursor: 'pointer' },
                      children: [
                        'Attach files (max 5, 256 KiB each): ',
                        jsx('input', { type: 'file', multiple: true, onChange: handleFileSelect, style: { marginLeft: '6px' } }),
                        formAttachments.length ? ` (${formAttachments.length} ready)` : '',
                      ],
                    }),
                    jsx('button', {
                      type: 'submit',
                      disabled: submitting,
                      style: btnStyle(true),
                      children: submitting ? 'Sealing…' : 'Seal & Encrypt',
                    }),
                  ],
                }),
              ],
            })
          : null,

        // Import bundle panel
        showImport
          ? jsxs('div', {
              style: {
                display: 'flex',
                flexDirection: 'column',
                gap: '8px',
                padding: '12px',
                borderRadius: '10px',
                border: '1px solid var(--ui-stroke-secondary)',
              },
              children: [
                jsx('div', { style: { fontSize: '13px', fontWeight: 600 }, children: 'Import Open Capsule Bundle' }),
                jsx('textarea', {
                  rows: 4,
                  placeholder: 'Paste hermes-timecapsule-export-v1 JSON bundle here…',
                  value: importText,
                  onChange: e => setImportText(e.target.value),
                  style: { ...inputStyle, fontFamily: 'monospace' },
                }),
                jsxs('div', {
                  style: { display: 'flex', gap: '8px' },
                  children: [
                    jsx('input', {
                      type: 'password',
                      placeholder: 'Optional passphrase for imported capsules',
                      value: importPass,
                      onChange: e => setImportPass(e.target.value),
                      style: inputStyle,
                    }),
                    jsx('button', {
                      type: 'button',
                      style: btnStyle(true),
                      onClick: () => void handleImport(),
                      children: 'Import',
                    }),
                  ],
                }),
              ],
            })
          : null,

        // Filter bar + open-only search
        jsxs('div', {
          style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '10px', flexWrap: 'wrap' },
          children: [
            jsxs('div', {
              style: { display: 'flex', gap: '6px', flexWrap: 'wrap' },
              children: [
                ['all', `All (${capsules.length})`],
                ['sealed', `Sealed (${counts.sealed || 0})`],
                ['grace', `Grace (${counts.grace || 0})`],
                ['open', `Open (${counts.open || 0})`],
                ['pending-deletion', `Deleting (${counts['pending-deletion'] || 0})`],
                ['deletions', `Ledger (${deletions.length})`],
              ].map(([key, label]) =>
                jsx(
                  'button',
                  {
                    type: 'button',
                    onClick: () => {
                      setFilter(key)
                      setSearchResults(null)
                    },
                    style: {
                      ...btnStyle(filter === key),
                      padding: '4px 10px',
                    },
                    children: label,
                  },
                  key,
                ),
              ),
            }),
            jsxs('form', {
              onSubmit: handleSearchOpen,
              style: { display: 'flex', gap: '6px', alignItems: 'center' },
              children: [
                jsx('input', {
                  type: 'search',
                  placeholder: 'Search open capsules only…',
                  value: searchText,
                  onChange: e => setSearchText(e.target.value),
                  style: { ...inputStyle, width: '210px', padding: '5px 9px' },
                }),
                jsx('button', { type: 'submit', style: btnStyle(false), children: 'Search' }),
              ],
            }),
          ],
        }),

        // Main split workspace: capsule list + detail drawer
        jsxs('div', {
          style: {
            display: 'grid',
            gridTemplateColumns: isNarrow ? '1fr' : 'minmax(280px, 1fr) minmax(320px, 1.15fr)',
            gap: '14px',
            flex: 1,
            minHeight: 0,
            overflow: 'hidden',
          },
          children: [
            // Left list column
            jsx('div', {
              style: {
                overflowY: 'auto',
                display: 'flex',
                flexDirection: 'column',
                gap: '8px',
                paddingRight: '4px',
              },
              children:
                filter === 'deletions'
                  ? deletions.length === 0
                    ? jsx('div', {
                        style: { color: 'var(--ui-text-tertiary)', fontSize: '13px', padding: '16px 0' },
                        children: 'No announced deletions recorded.',
                      })
                    : deletions.map(d =>
                        jsxs(
                          'div',
                          {
                            style: {
                              padding: '10px 12px',
                              borderRadius: '8px',
                              border: '1px solid var(--ui-stroke-secondary)',
                              fontSize: '12px',
                            },
                            children: [
                              jsxs('div', {
                                style: { display: 'flex', justifyContent: 'space-between', fontWeight: 600 },
                                children: [
                                  jsx('span', { children: `${d.id}${d.label ? ` · ${d.label}` : ''}` }),
                                  jsx('span', { style: { color: 'var(--ui-text-tertiary)' }, children: fmtUtc(d.deleted_at) }),
                                ],
                              }),
                              jsx('div', {
                                style: { color: 'var(--ui-text-tertiary)', marginTop: '4px' },
                                children: `${d.reason || 'deleted'} · ${d.was_opened ? 'was opened' : 'never opened'} · ${d.seal_mode || 'vault'}`,
                              }),
                            ],
                          },
                          `${d.id}-${d.deleted_at}`,
                        ),
                      )
                  : searchResults
                    ? jsxs('div', {
                        style: { display: 'flex', flexDirection: 'column', gap: '8px' },
                        children: [
                          jsxs('div', {
                            style: { fontSize: '12px', color: 'var(--ui-text-tertiary)', display: 'flex', justifyContent: 'space-between' },
                            children: [
                              jsx('span', {
                                children: `${searchResults.count} match(es) in open capsules${searchResults.passphrase_open_skipped ? ` (${searchResults.passphrase_open_skipped} passphrase-locked skipped)` : ''}`,
                              }),
                              jsx('button', {
                                type: 'button',
                                style: { background: 'none', border: 'none', color: 'var(--ui-accent)', cursor: 'pointer', fontSize: '12px' },
                                onClick: () => {
                                  setSearchResults(null)
                                  setSearchText('')
                                },
                                children: 'Clear',
                              }),
                            ],
                          }),
                          ...(searchResults.matches || []).map(m =>
                            jsxs(
                              'button',
                              {
                                type: 'button',
                                onClick: () => void inspectCapsule(m.id),
                                style: {
                                  textAlign: 'left',
                                  padding: '10px 12px',
                                  borderRadius: '8px',
                                  border: `1px solid ${selectedId === m.id ? 'var(--ui-accent)' : 'var(--ui-stroke-secondary)'}`,
                                  background: 'transparent',
                                  color: 'inherit',
                                  cursor: 'pointer',
                                },
                                children: [
                                  jsxs('div', {
                                    style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center' },
                                    children: [
                                      jsx('strong', { style: { fontSize: '13px' }, children: `${m.id}${m.label ? ` — ${m.label}` : ''}` }),
                                      jsx(StatusBadge, { status: m.status }),
                                    ],
                                  }),
                                  m.snippet
                                    ? jsx('div', {
                                        style: { fontSize: '12px', color: 'var(--ui-text-secondary)', marginTop: '6px' },
                                        children: m.snippet,
                                      })
                                    : null,
                                ],
                              },
                              m.id,
                            ),
                          ),
                        ],
                      })
                    : loading
                      ? jsx('div', { style: { fontSize: '13px', color: 'var(--ui-text-tertiary)' }, children: 'Loading vault…' })
                      : visibleCapsules.length === 0
                        ? jsx('div', {
                            style: { fontSize: '13px', color: 'var(--ui-text-tertiary)', padding: '16px 0' },
                            children: 'No capsules in this view.',
                          })
                        : visibleCapsules.map(cap => {
                            const pct =
                              cap.status === 'grace'
                                ? progressRatio(cap.grace_started_at, cap.grace_ends_at)
                                : cap.status === 'pending-deletion'
                                  ? progressRatio(cap.pending_deletion_at, cap.delete_after)
                                  : cap.condition?.type === 'date'
                                    ? progressRatio(cap.sealed_at, cap.condition.date)
                                    : null
                            return jsxs(
                              'button',
                              {
                                type: 'button',
                                onClick: () => void inspectCapsule(cap.id),
                                style: {
                                  textAlign: 'left',
                                  padding: '12px',
                                  borderRadius: '10px',
                                  border: `1px solid ${selectedId === cap.id ? 'var(--ui-accent)' : 'var(--ui-stroke-secondary)'}`,
                                  background: 'transparent',
                                  color: 'inherit',
                                  cursor: 'pointer',
                                },
                                children: [
                                  jsxs('div', {
                                    style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' },
                                    children: [
                                      jsx('span', {
                                        style: { fontWeight: 700, fontSize: '13px' },
                                        children: `${cap.id}${cap.label ? ` · ${cap.label}` : ''}`,
                                      }),
                                      jsx(StatusBadge, { status: cap.status }),
                                    ],
                                  }),
                                  jsx('div', {
                                    style: { fontSize: '12px', color: 'var(--ui-text-secondary)', marginTop: '4px' },
                                    children: conditionSummary(cap),
                                  }),
                                  jsxs('div', {
                                    style: {
                                      display: 'flex',
                                      gap: '8px',
                                      flexWrap: 'wrap',
                                      fontSize: '11px',
                                      color: 'var(--ui-text-tertiary)',
                                      marginTop: '6px',
                                    },
                                    children: [
                                      jsx('span', { children: cap.seal_mode === 'passphrase' ? 'Passphrase-encrypted' : 'Vault-encrypted' }),
                                      cap.attachment_count ? jsx('span', { children: `${cap.attachment_count} attachment(s)` }) : null,
                                      ...(cap.tags || []).map(t => jsx('span', { children: `#${t}` }, t)),
                                    ],
                                  }),
                                  jsx(ProgressBar, { pct }),
                                ],
                              },
                              cap.id,
                            )
                          }),
            }),

            // Right detail panel
            jsx('div', {
              style: {
                overflowY: 'auto',
                padding: '14px',
                borderRadius: '10px',
                border: '1px solid var(--ui-stroke-secondary)',
                display: 'flex',
                flexDirection: 'column',
                gap: '12px',
              },
              children: !selectedId
                ? jsx('div', {
                    style: { color: 'var(--ui-text-tertiary)', fontSize: '13px' },
                    children: 'Select a capsule to inspect its seal metadata, grace ladder, or decrypted contents (when open).',
                  })
                : detailLoading || !detail
                  ? jsx('div', { style: { color: 'var(--ui-text-tertiary)', fontSize: '13px' }, children: 'Inspecting…' })
                  : jsxs('div', {
                      style: { display: 'flex', flexDirection: 'column', gap: '12px' },
                      children: [
                        jsxs('div', {
                          style: { display: 'flex', justifyContent: 'space-between', alignItems: 'center' },
                          children: [
                            jsx('h2', {
                              style: { margin: 0, fontSize: '16px', fontWeight: 700 },
                              children: `${detail.id}${detail.label ? ` — ${detail.label}` : ''}`,
                            }),
                            jsx(StatusBadge, { status: detail.status }),
                          ],
                        }),
                        jsx(GraceLadder, { status: detail.status, cap: detail }),
                        jsxs('div', {
                          style: {
                            display: 'grid',
                            gridTemplateColumns: '1fr 1fr',
                            gap: '6px 12px',
                            fontSize: '12px',
                            color: 'var(--ui-text-secondary)',
                          },
                          children: [
                            jsx('div', { children: `Condition: ${conditionSummary(detail)}` }),
                            jsx('div', { children: `Seal mode: ${detail.seal_mode}` }),
                            jsx('div', { children: `Sealed at: ${fmtUtc(detail.sealed_at)}` }),
                            jsx('div', { children: `Sealed by: ${detail.sealed_by || 'unspecified'}` }),
                            detail.grace_ends_at ? jsx('div', { children: `Grace ends: ${fmtUtc(detail.grace_ends_at)}` }) : null,
                            detail.delete_after ? jsx('div', { children: `Deletes after: ${fmtUtc(detail.delete_after)}` }) : null,
                            detail.opened_at ? jsx('div', { children: `Opened at: ${fmtUtc(detail.opened_at)}` }) : null,
                          ],
                        }),

                        // Content zone: strictly enforces the seal rule
                        detail.status !== 'open'
                          ? jsx('div', {
                              style: {
                                padding: '14px',
                                borderRadius: '8px',
                                border: '1px dashed var(--ui-stroke-secondary)',
                                fontSize: '13px',
                                color: 'var(--ui-text-secondary)',
                              },
                              children:
                                detail.status === 'grace'
                                  ? `Sealed in grace until ${fmtUtc(detail.grace_ends_at)}. Content remains encrypted until grace ends.`
                                  : detail.status === 'pending-deletion'
                                    ? `Scheduled for permanent deletion at ${fmtUtc(detail.delete_after)}. Restore before the countdown expires.`
                                    : 'Sealed. Message and attachments remain encrypted at rest until the release condition and grace period complete.',
                            })
                          : detail.requires_passphrase
                            ? jsxs('div', {
                                style: {
                                  padding: '12px',
                                  borderRadius: '8px',
                                  border: '1px solid var(--ui-stroke-secondary)',
                                  display: 'flex',
                                  flexDirection: 'column',
                                  gap: '8px',
                                },
                                children: [
                                  jsx('div', {
                                    style: { fontSize: '12px', color: 'var(--ui-text-secondary)' },
                                    children: 'This capsule is open, and its payload is passphrase-encrypted. Enter the passphrase to decrypt:',
                                  }),
                                  jsxs('div', {
                                    style: { display: 'flex', gap: '8px' },
                                    children: [
                                      jsx('input', {
                                        type: 'password',
                                        placeholder: 'Passphrase',
                                        value: unlockPass,
                                        onChange: e => setUnlockPass(e.target.value),
                                        style: inputStyle,
                                      }),
                                      jsx('button', {
                                        type: 'button',
                                        style: btnStyle(true),
                                        onClick: () => void handleUnlockPassphrase(),
                                        children: 'Decrypt',
                                      }),
                                    ],
                                  }),
                                ],
                              })
                            : jsxs('div', {
                                style: { display: 'flex', flexDirection: 'column', gap: '10px' },
                                children: [
                                  jsx('pre', {
                                    style: {
                                      margin: 0,
                                      padding: '12px',
                                      borderRadius: '8px',
                                      border: '1px solid var(--ui-stroke-secondary)',
                                      whiteSpace: 'pre-wrap',
                                      wordBreak: 'break-word',
                                      fontFamily: 'inherit',
                                      fontSize: '13px',
                                      lineHeight: 1.55,
                                    },
                                    children: detail.content || '',
                                  }),
                                  (detail.attachments || []).length > 0
                                    ? jsxs('div', {
                                        style: { display: 'flex', flexDirection: 'column', gap: '6px' },
                                        children: [
                                          jsx('div', { style: { fontSize: '12px', fontWeight: 600 }, children: 'Attachments' }),
                                          ...detail.attachments.map(att =>
                                            jsxs(
                                              'div',
                                              {
                                                style: {
                                                  display: 'flex',
                                                  justifyContent: 'space-between',
                                                  alignItems: 'center',
                                                  padding: '6px 10px',
                                                  borderRadius: '6px',
                                                  border: '1px solid var(--ui-stroke-secondary)',
                                                  fontSize: '12px',
                                                },
                                                children: [
                                                  jsx('span', { children: `${att.filename} (${Math.ceil((att.size_bytes || 0) / 1024)} KiB)` }),
                                                  jsx('button', {
                                                    type: 'button',
                                                    style: btnStyle(false),
                                                    onClick: () => downloadBase64File(att.filename, att.mime_type, att.content_b64),
                                                    children: 'Download',
                                                  }),
                                                ],
                                              },
                                              att.filename,
                                            ),
                                          ),
                                        ],
                                      })
                                    : null,
                                ],
                              }),

                        // State-gated action row (never offers disallowed transitions)
                        jsxs('div', {
                          style: {
                            display: 'flex',
                            flexWrap: 'wrap',
                            gap: '8px',
                            alignItems: 'center',
                            borderTop: '1px solid var(--ui-stroke-secondary)',
                            paddingTop: '10px',
                          },
                          children: [
                            (detail.status === 'sealed' && detail.condition?.type === 'manual') || detail.status === 'grace'
                              ? jsx('input', {
                                  type: 'text',
                                  placeholder: 'Sealer name (if required)',
                                  value: actionAuthor,
                                  onChange: e => setActionAuthor(e.target.value),
                                  style: { ...inputStyle, width: '170px', padding: '5px 8px' },
                                })
                              : null,
                            detail.status === 'sealed' && detail.condition?.type === 'manual'
                              ? jsx('button', {
                                  type: 'button',
                                  style: btnStyle(true),
                                  onClick: () => void handleOpenManual(detail.id),
                                  children: 'Release into Grace',
                                })
                              : null,
                            detail.status === 'grace'
                              ? jsx('button', {
                                  type: 'button',
                                  style: btnStyle(true),
                                  onClick: () => void handleReseal(detail.id),
                                  children: 'Re-seal Capsule',
                                })
                              : null,
                            detail.status === 'open' && !detail.requires_passphrase
                              ? jsx('button', {
                                  type: 'button',
                                  style: btnStyle(false),
                                  onClick: () => void handleExport(detail.id),
                                  children: 'Export Bundle',
                                })
                              : null,
                            detail.status === 'pending-deletion'
                              ? jsx('button', {
                                  type: 'button',
                                  style: btnStyle(true),
                                  onClick: () => void handleRestore(detail.id),
                                  children: 'Restore Capsule',
                                })
                              : jsx('button', {
                                  type: 'button',
                                  style: btnStyle(false),
                                  onClick: () => void handleDelete(detail.id),
                                  children: 'Schedule Deletion',
                                }),
                          ],
                        }),
                      ],
                    }),
            }),
          ],
        }),
      ],
    })
  }
}

export default {
  id: 'timecapsule',
  name: 'Time Capsule',
  register(ctx) {
    const VaultPage = createVaultPage(ctx)
    const StatusChip = createStatusBarChip(ctx)

    ctx.registerMany([
      {
        id: 'vault-route',
        area: ROUTES_AREA,
        data: { path: ROUTE_PATH },
        render: () => jsx(VaultPage, {}),
      },
      {
        id: 'vault-nav',
        area: SIDEBAR_NAV_AREA,
        data: { path: ROUTE_PATH, label: 'Time Capsule', codicon: 'lock' },
      },
      {
        id: 'vault-palette-open',
        area: PALETTE_AREA,
        data: {
          id: 'timecapsule.openVault',
          label: 'Open Time Capsule Vault',
          keywords: ['timecapsule', 'vault', 'seal', 'capsule'],
          run: () => host.navigate(ROUTE_PATH),
        },
      },
      {
        id: 'vault-statusbar',
        area: STATUSBAR_AREAS.right,
        order: 125,
        render: () => jsx(StatusChip, {}),
      },
    ])
  },
}
