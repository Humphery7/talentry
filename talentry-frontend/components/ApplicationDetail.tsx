'use client'
import Link from 'next/link'
import { useCallback, useEffect, useState } from 'react'
import { loadSession } from '@/lib/auth'
import { ApiError, call, documentPdf, STATUS_TEXT, WORKING, type Attention, type Detail, type Field } from '@/lib/applications'
import { invalidateAppliedJobs } from '@/lib/useAppliedJobs'

const SOURCE: Record<string, string> = {
  profile: 'From your profile',
  draft: 'AI draft, please check',
  user: 'Your answer',
  user_edit: 'Edited by you',
  saved: 'Your saved answer',
  document: 'Document',
  site: 'Pre-filled by the site',
  skip: 'Left blank',
}
const EDITABLE = ['needs_input', 'pending_approval', 'approved', 'failed']

export default function ApplicationDetail({ id }: { id: string }) {
  const [data, setData] = useState<Detail | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    if (!loadSession()) { setError('Log in to see this application.'); return }
    try {
      setData(await call<Detail>(`/${id}`))
      setError('')
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not load.')
    }
  }, [id])

  useEffect(() => { void load() }, [load])
  useEffect(() => {
    if (!data || !WORKING.includes(data.status)) return
    const timer = setInterval(load, 4000)
    return () => clearInterval(timer)
  }, [data, load])

  async function act(path: string, method = 'POST', body?: unknown, confirmText?: string) {
    if (confirmText && !window.confirm(confirmText)) return false
    setBusy(true)
    setError('')
    try {
      await call(`/${id}${path}`, method, body)
      // Cancelling removes the job from the applied set; retrying or approving
      // changes its status. Either way, cards should re-read the truth.
      invalidateAppliedJobs()
      await load()
      return true
    } catch (err) {
      setError(err instanceof ApiError ? err.messages.join(' ') : 'Something went wrong.')
      return false
    } finally {
      setBusy(false)
    }
  }

  if (!data) return <div className="panel">{error || 'Loading…'}</div>

  const [label, hint] = STATUS_TEXT[data.status]
  const open = data.attention.filter(item => item.answer === null)
  const questions = open.filter(item => item.kind === 'question')
  const manual = open.filter(item => item.kind === 'manual')
  const codeItem = open.find(item => item.kind === 'code')
  const filled = data.fields.filter(field => field.status !== 'skipped')
  const blank = data.fields.filter(field => field.status === 'skipped')
  const editable = EDITABLE.includes(data.status)
  const settled = data.status === 'unconfirmed' || data.status === 'failed'
  const employerUrl = data.applyUrl
  const coverLetter = data.documents.cover_letter

  return (
    <div>
      <Link href="/applications" className="back">← All applications</Link>
      <div className="panel" style={{ marginTop: 20 }}>
        <h2 style={{ fontSize: 28 }}>{data.jobTitle ?? 'Application'}</h2>
        <span className="m">
          {data.company ?? ''} · <Link href={`/jobs/${data.jobId}`} style={{ textDecoration: 'underline' }}>job posting</Link>
        </span>
        <p style={{ margin: '16px 0 0' }}>
          <span className="chip" aria-live="polite">{label}</span> <span className="m">{hint}</span>
        </p>
        {data.error && data.status !== 'unconfirmed' && <p role="alert" className="m" style={{ marginTop: 10 }}>{data.error}</p>}
        {error && <p role="alert" style={{ marginTop: 10, color: 'var(--err, #c0392b)' }}>{error}</p>}
        {data.result?.confirmation && <p className="m" style={{ marginTop: 10 }}>Employer message: “{data.result.confirmation}”</p>}
        {data.result?.manual && <p className="m" style={{ marginTop: 10 }}>You submitted this yourself.</p>}
      </div>

      {data.status === 'failed' && (
        <div className="panel" role="alert" style={{ marginTop: 16 }}>
          <b>I couldn’t finish this application</b>
          <p style={{ margin: '8px 0' }}>
            {data.error ?? 'Something went wrong on the employer’s site.'}
          </p>
          <p className="m" style={{ margin: 0 }}>
            {manual.length > 0
              ? 'Nothing was submitted. I could not fill some fields automatically, so it is best to finish this one on the employer’s site — use “Copy my details” below so you do not retype anything. You can also click “Try again” to let me retry.'
              : 'Nothing you typed is lost. Try again picks up where I stopped, and you will not be asked the same questions again.'}
          </p>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, marginTop: 14 }}>
            {manual.length > 0 && employerUrl && (
              <a className="btn" style={{ width: 'auto', padding: '0 24px', textDecoration: 'none' }} href={employerUrl} target="_blank" rel="noreferrer">
                Open employer’s page
              </a>
            )}
            <button className="btn" style={{ width: 'auto', padding: '0 24px' }} disabled={busy} onClick={() => void act('/retry')}>
              Try again
            </button>
          </div>
        </div>
      )}

      {data.status === 'cancelled' && (
        <div className="panel" role="status" style={{ marginTop: 16 }}>
          <b>This application is withdrawn</b>
          <p className="m" style={{ margin: '8px 0 0' }}>
            Talentry stopped working on it and nothing was sent to the employer.
            Your answers and documents are still saved. If you did not mean to
            stop it, reopen it below and it picks up where it left off.
          </p>
          <button className="btn" style={{ width: 'auto', padding: '0 24px', marginTop: 14 }} disabled={busy}
            onClick={() => void act('/retry')}>
            Reopen application
          </button>
        </div>
      )}

      {data.status === 'pending_approval' && (
        <div className="panel" role="status" style={{ marginTop: 16 }}>
          <b>Ready for you to check</b>
          <p className="m" style={{ margin: '6px 0 0' }}>
            {filled.length} answer{filled.length === 1 ? '' : 's'} ·{' '}
            {[data.documents.cv ? 'tailored CV' : '', coverLetter ? 'cover letter' : '']
              .filter(Boolean)
              .join(' and ') || 'no documents'}{' '}
            attached. Nothing is sent until you click <b>Approve &amp; submit</b>.
          </p>
        </div>
      )}

      {data.status === 'awaiting_code' && codeItem && (
        <CodePrompt
          item={codeItem}
          busy={busy}
          onSend={(code) => act('/answers', 'POST', { answers: [{ id: codeItem.id, answer: code }] })}
        />
      )}

      {data.status === 'awaiting_code' && !codeItem && (
        <div className="panel" role="status" style={{ marginTop: 16 }}>
          <b>Checking the code…</b>
          <p className="m" style={{ margin: '6px 0 0' }}>
            Talentry is entering it on the employer’s page. This usually takes a few seconds.
          </p>
        </div>
      )}

      {data.status === 'unconfirmed' && (
        <Unconfirmed data={data} busy={busy} act={act} />
      )}

      {questions.length > 0 && (
        <Questions
          items={questions}
          busy={busy}
          onSave={(answers) => act('/answers', 'POST', { answers })}
        />
      )}

      {manual.map(item => (
        <div key={item.id} className="panel" style={{ marginTop: 16 }}>
          <b>Action needed from you</b>
          <p style={{ margin: '8px 0' }}>{item.question}</p>
          {item.why && <p className="m">{item.why}</p>}
          <p className="m" style={{ margin: '8px 0 16px' }}>
            {data.status === 'needs_input'
              ? 'Talentry cannot do this step in its own browser. Finish it on the employer’s site, then click “I’ve sorted it, retry” — it picks up where it stopped and keeps every answer you already gave.'
              : data.status === 'pending_approval'
                ? 'Talentry stopped before sending anything, so nothing has been submitted. Review the details below, then click “Approve & submit” — it fills the form again from these answers.'
                : data.status === 'failed'
                  ? 'Talentry stopped before finishing and nothing was submitted. Your answers are kept — click “Try again” to pick up where it stopped.'
                  : 'Open the employer’s page to finish this step. If it has already gone through there, click “It went through”.'}
            {filled.length > 0 && ' Use “Copy my details” below so you do not retype anything.'}
          </p>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12 }}>
            {employerUrl && <a className="btn" style={{ width: 'auto', padding: '0 24px', textDecoration: 'none' }} href={employerUrl} target="_blank" rel="noreferrer">Open employer’s page</a>}
            {data.status === 'needs_input' && (
              <button className="btn" style={{ width: 'auto', padding: '0 24px' }} disabled={busy || questions.length > 0} onClick={() => void act('/resume')}>I’ve sorted it, retry</button>
            )}
            {data.status === 'pending_approval' && (
              <button className="btn" style={{ width: 'auto', padding: '0 24px' }} disabled={busy || questions.length > 0}
                onClick={() => void act('/approve', 'POST', {}, `Submit this application to ${data.company ?? 'the employer'}? They will receive exactly what is shown here. This cannot be undone.`)}>
                Approve &amp; submit
              </button>
            )}
            {data.status === 'failed' && (
              <button className="btn" style={{ width: 'auto', padding: '0 24px' }} disabled={busy} onClick={() => void act('/retry')}>Try again</button>
            )}
            {data.status === 'unconfirmed' && (
              <button className="btn" style={{ width: 'auto', padding: '0 24px' }} disabled={busy}
                onClick={() => void act('/manual-complete', 'POST', {}, 'Mark as submitted? Only if you checked it went through.')}>
                It went through
              </button>
            )}
            {['needs_input', 'pending_approval', 'failed'].includes(data.status) && (
              <button className="btn" style={{ width: 'auto', padding: '0 24px' }} disabled={busy} onClick={() => void act('/manual-complete', 'POST', {}, 'Mark this as submitted? Only do this if you really submitted it yourself.')}>I submitted it myself</button>
            )}
          </div>
        </div>
      ))}

      {['needs_input', 'pending_approval', 'unconfirmed', 'failed'].includes(data.status) && (
        <CopyDetails data={data} fields={filled} />
      )}

      {data.warnings.length > 0 && (
        <div className="panel" role="status" style={{ marginTop: 16 }}>
          <b>Please check</b>
          {data.warnings.map(warning => <p key={warning} className="m" style={{ marginTop: 6 }}>{warning}</p>)}
        </div>
      )}

      {filled.length > 0 && (
        <div className="panel" style={{ marginTop: 16 }}>
          <b>Application answers</b>
          <div style={{ display: 'grid', gap: 14, marginTop: 14 }}>
            {filled.map(field => (
              <FieldRow
                key={field.key}
                field={field}
                disabled={!editable || busy}
                onSave={(value) => act('/fields', 'PUT', { key: field.key, value })}
              />
            ))}
          </div>
          {blank.length > 0 && (
            <p className="m" style={{ marginTop: 16 }}>
              Left blank: {blank.map(field => field.label).join(', ')}
              {blank.some(field => field.note) ? '. These were optional or needed your own answer.' : ''}
            </p>
          )}
        </div>
      )}

      {(data.documents.cv || coverLetter) && (
        <div style={{ display: 'grid', gap: 16, marginTop: 16 }}>
          {(['cv', 'cover_letter'] as const).map(kind => {
            const document = data.documents[kind]
            return document ? (
              <DocEditor
                key={`${kind}-${document.version}`}
                kind={kind}
                appId={data.id}
                document={document}
                title={`${data.jobTitle ?? 'Application'} — ${kind === 'cv' ? 'CV' : 'Cover letter'}`}
                disabled={!editable || busy}
                onSave={(content) => act(`/documents/${kind}`, 'PUT', { content })}
                onRegenerate={() => act(`/documents/${kind}/regenerate`, 'POST', {}, 'Regenerate this document? Your edits to the current version are kept as a previous version.')}
              />
            ) : null
          })}
        </div>
      )}
      {!coverLetter && editable && (
        <button className="chip" style={{ marginTop: 12 }} disabled={busy} onClick={() => void act('/documents/cover_letter/regenerate')}>
          Add a cover letter
        </button>
      )}

      {data.screenshot && (
        <details className="panel" style={{ marginTop: 16 }}>
          <summary>Page as Talentry last saw it</summary>
          <img
            src={`data:image/jpeg;base64,${data.screenshot}`}
            alt="Screenshot of the employer's application form"
            style={{ width: '100%', marginTop: 12, borderRadius: 12 }}
          />
        </details>
      )}

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, marginTop: 24 }}>
        {data.status === 'pending_approval' && (
          <button className="btn" style={{ width: 'auto', padding: '0 28px' }} disabled={busy}
            onClick={() => void act('/approve', 'POST', {}, `Submit this application to ${data.company ?? 'the employer'}? They will receive exactly what is shown here. This cannot be undone.`)}>
            Approve &amp; submit
          </button>
        )}
        {['failed', 'cancelled'].includes(data.status) && (
          <button className="btn" style={{ width: 'auto', padding: '0 28px' }} disabled={busy} onClick={() => void act('/retry')}>{data.status === 'cancelled' ? 'Reopen application' : 'Try again'}</button>
        )}
      </div>

      {(['queued', 'in_progress', 'needs_input', 'pending_approval', 'approved', 'awaiting_code', 'unconfirmed', 'failed'] as string[]).includes(data.status) && (
        <div className="panel" style={{ marginTop: 24 }}>
          <b>{settled ? 'Stop working on this application' : 'Withdraw this application'}</b>
          <p className="m" style={{ margin: '6px 0 0' }}>
            {data.status === 'unconfirmed'
              ? 'Remove this from your list without retrying. This only stops Talentry — it cannot unsend anything the employer may already have received, so check their site first. You can reopen it later.'
              : data.status === 'failed'
                ? 'Remove this from your list without retrying. Nothing was sent to the employer, and you can reopen it later.'
                : 'Talentry will stop working on it. Nothing is sent to the employer, and you can reopen it later.'}
          </p>
          <WithdrawButton
            busy={busy}
            onWithdraw={() => act('/cancel')}
            label={settled ? 'Stop and remove application' : 'Withdraw application'}
            confirmLabel={settled ? 'Stop it' : 'Withdraw it'}
            description={settled
              ? 'This stops Talentry and clears the application from your list. It cannot unsend anything already sent. Type WITHDRAW to confirm.'
              : 'This stops Talentry and withdraws the application. Type WITHDRAW to confirm.'}
          />
        </div>
      )}

      <details className="panel" style={{ marginTop: 24 }}>
        <summary>Activity</summary>
        <ul style={{ listStyle: 'none', marginTop: 12, display: 'grid', gap: 6 }}>
          {data.events.map((event, index) => (
            <li key={`${event.createdAt}-${index}`} className="m">
              {new Date(event.createdAt).toLocaleString()} — {event.message}
            </li>
          ))}
        </ul>
      </details>
    </div>
  )
}

function CodePrompt({ item, busy, onSend }: {
  item: Attention
  busy: boolean
  onSend: (code: string) => Promise<boolean>
}) {
  const [code, setCode] = useState('')
  const [sending, setSending] = useState(false)
  const blocked = busy || sending
  return (
    <div className="panel" role="status" style={{ marginTop: 16 }}>
      <b>{item.question}</b>
      <p style={{ margin: '8px 0' }}>
        {item.why ?? 'The employer emailed a one-time code.'}
      </p>
      <p className="m" style={{ margin: '0 0 12px' }}>
        Everything is already filled in on the employer’s page — paste the code and Talentry
        will submit it for you. The page is held open for 15 minutes. If it expires, click
        “Try again” and the employer will email a fresh code.
      </p>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          const value = code.trim()
          if (!value || blocked) return
          setSending(true)
          void onSend(value).then((ok) => {
            setSending(false)
            if (ok) setCode('')
          })
        }}
        style={{ display: 'flex', flexWrap: 'wrap', gap: 12 }}
      >
        <input
          className="f"
          style={{ maxWidth: 280 }}
          value={code}
          disabled={blocked}
          onChange={(event) => setCode(event.target.value)}
          placeholder="Code from your email"
          aria-label="Security code"
          autoComplete="one-time-code"
          autoFocus
        />
        <button className="btn" type="submit" style={{ width: 'auto', padding: '0 24px' }} disabled={blocked || !code.trim()}>
          Submit code
        </button>
      </form>
    </div>
  )
}

function Unconfirmed({ data, busy, act }: {
  data: Detail
  busy: boolean
  act: (path: string, method?: string, body?: unknown, confirmText?: string) => Promise<boolean>
}) {
  const outcome = data.result?.outcome
  const code = outcome === 'verification_code'
  const codeTimeout = outcome === 'code_timeout'
  const captchaHint = /captcha|not a robot|prove (that )?you are (a )?human/i.test(data.error ?? '')
  const captcha = outcome === 'captcha' || captchaHint
  const notSent =
    outcome === 'form_still_present' ||
    outcome === 'code_timeout' ||
    captcha
  const unreadable = outcome === 'submit_unreadable'
  const title = code
    ? 'One step left: the employer’s security code'
    : captcha
      ? 'The employer asked Talentry for a CAPTCHA'
      : notSent
        ? 'Talentry did not submit this one'
        : unreadable
          ? 'Submit was clicked, but the result is unknown'
          : 'Check whether this one went through'
  return (
    <div className="panel" role="status" style={{ marginTop: 16 }}>
      <b>{title}</b>
      <p style={{ margin: '8px 0' }}>
        {captcha
          ? 'The employer’s bot protection showed Talentry a CAPTCHA challenge. You may not see one yourself — it can challenge an automated browser while a normal browser goes straight through.'
          : data.error ?? 'Talentry could not tell what happened after the submit click.'}
      </p>
      <ol className="m" style={{ margin: '0 0 16px', paddingLeft: 20, display: 'grid', gap: 4 }}>
        {code ? (
          <>
            <li>Open the employer’s page below.</li>
            <li>Enter the code they emailed you, then finish submitting.</li>
            <li>Once the employer confirms it, click “It went through”.</li>
          </>
        ) : codeTimeout ? (
          <>
            <li>Click “Try again” and keep your email open.</li>
            <li>The employer emails a fresh code; paste it in Talentry to finish.</li>
            <li>You have 15 minutes before the page closes again.</li>
          </>
        ) : captcha ? (
          <>
            <li>Open the employer’s page and submit it yourself — it may not ask you for a CAPTCHA.</li>
            <li>When the employer confirms, click “It went through”.</li>
            <li>If you would rather not, use “Stop and remove application” below to clear it from your list.</li>
          </>
        ) : notSent ? (
          <>
            <li>Open the employer’s page and submit the form there.</li>
            <li>When it confirms, click “It went through”.</li>
            <li>To let Talentry try again instead, click “It didn’t, try again”.</li>
          </>
        ) : unreadable ? (
          <>
            <li>Check your email and the employer’s site for a confirmation.</li>
            <li>If you find one, click “It went through” — do not retry.</li>
            <li>Only if there is no confirmation anywhere, click “It didn’t, try again”. That submits again and can create a duplicate.</li>
          </>
        ) : (
          <>
            <li>Check your email and the employer’s site for a confirmation.</li>
            <li>If you find one, click “It went through”.</li>
            <li>If there is none, click “It didn’t, try again”.</li>
          </>
        )}
      </ol>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12 }}>
        {data.applyUrl && (
          <a className="btn" style={{ width: 'auto', padding: '0 24px', textDecoration: 'none' }} href={data.applyUrl} target="_blank" rel="noreferrer">Open employer’s page</a>
        )}
        <button className="btn" style={{ width: 'auto', padding: '0 24px' }} disabled={busy}
          onClick={() => void act('/manual-complete', 'POST', {}, 'Mark as submitted? Only if you checked it went through.')}>
          It went through
        </button>
        {!captcha && (
          <button className="chip" disabled={busy}
            onClick={() => void act('/retry', 'POST', { confirmNotSubmitted: true }, unreadable
              ? 'Only continue if you checked your email and the employer site and found NO confirmation. Retrying will submit the application again, which can create a duplicate. Continue?'
              : codeTimeout
                ? 'Talentry will fill and submit this application again and the employer will email a fresh code. Keep your email open. Continue?'
                : 'Confirm you checked your email and the employer site and the application was NOT submitted?')}>
            {codeTimeout ? 'Try again' : 'It didn’t, try again'}
          </button>
        )}
      </div>
      <p className="m" style={{ margin: '12px 0 0' }}>
        Retrying keeps every answer you already gave, so nothing will be asked twice.
      </p>
    </div>
  )
}

function CopyDetails({ data, fields }: { data: Detail; fields: Field[] }) {
  const [copied, setCopied] = useState<'idle' | 'done' | 'failed'>('idle')
  const lines: string[] = []

  const title = data.jobTitle
    ? `Application: ${data.jobTitle}${data.company ? ` at ${data.company}` : ''}`
    : 'Application details'
  lines.push(title, '')

  const candidate = data.candidate
  const contact = [
    candidate?.name && `Name: ${candidate.name}`,
    candidate?.email && `Email: ${candidate.email}`,
    candidate?.phone && `Phone: ${candidate.phone}`,
    candidate?.location && `Location: ${candidate.location}`,
    candidate?.linkedinUrl && `LinkedIn: ${candidate.linkedinUrl}`,
    candidate?.githubUrl && `GitHub: ${candidate.githubUrl}`,
    candidate?.websiteUrl && `Website: ${candidate.websiteUrl}`,
  ].filter((line): line is string => Boolean(line))
  if (contact.length) lines.push('My details', ...contact, '')

  const answers = fields
    .filter(field => field.kind !== 'file' && field.value.trim())
    .map(field => `${field.label}: ${field.value}`)
  if (answers.length) lines.push('Answers Talentry filled in', ...answers, '')

  const documents = [
    data.documents.cv ? 'the tailored CV' : '',
    data.documents.cover_letter ? 'the cover letter' : '',
  ].filter(Boolean)
  if (documents.length) {
    lines.push(`Attach ${documents.join(' and ')} — use “Download PDF” on this page.`)
  }

  const text = lines.join('\n').trim()

  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      setCopied('done')
    } catch {
      setCopied('failed')
    }
  }

  return (
    <div className="panel" style={{ marginTop: 16 }}>
      <b>Applying yourself?</b>
      <p className="m" style={{ margin: '6px 0 12px' }}>
        Copies your name, email, phone and links, every answer Talentry filled in, and a note
        on which documents to attach. You only need this when a CAPTCHA or a login stops the
        agent.
      </p>
      <button className="chip" disabled={!text} onClick={() => void copy()}>Copy my details</button>
      {copied === 'done' && <span className="m" role="status" style={{ marginLeft: 10 }}>Copied.</span>}
      {copied === 'failed' && (
        <textarea
          className="f"
          readOnly
          value={text}
          aria-label="Details to copy"
          style={{ height: 220, marginTop: 12 }}
        />
      )}
    </div>
  )
}

function Questions({ items, busy, onSave }: { items: Detail['attention']; busy: boolean; onSave: (answers: { id: string; answer: string }[]) => void }) {
  const [values, setValues] = useState<Record<string, string>>({})
  const ready = items.every(item => (values[item.id] ?? '').trim())
  return (
    <div className="panel" style={{ marginTop: 16 }}>
      <b>Talentry needs your answers to continue</b>
      <p className="m" style={{ margin: '6px 0 16px' }}>
        Everything it could not answer is here, in one go. Personal details like your phone
        and links are reused next time; answers that depend on the job — pay, notice period,
        work authorization — are only used for this application.
      </p>
      <div style={{ display: 'grid', gap: 16 }}>
        {items.map(item => (
          <label key={item.id} style={{ display: 'grid', gap: 6 }}>
            <span>
              <b>{item.question}</b>
              {item.sensitive && <span className="chip" style={{ marginLeft: 8 }}>sensitive</span>}
            </span>
            {item.why && <span className="m">{item.why}</span>}
            {item.options?.length ? (
              <select className="f" value={values[item.id] ?? ''} onChange={event => setValues({ ...values, [item.id]: event.target.value })}>
                <option value="">Choose…</option>
                {item.options.map(option => <option key={option}>{option}</option>)}
              </select>
            ) : (
              <input className="f" value={values[item.id] ?? ''} onChange={event => setValues({ ...values, [item.id]: event.target.value })} />
            )}
          </label>
        ))}
      </div>
      <button className="btn" style={{ width: 'auto', padding: '0 28px', marginTop: 20 }} disabled={busy || !ready}
        onClick={() => onSave(items.map(item => ({ id: item.id, answer: (values[item.id] ?? '').trim() })))}>
        Save and continue
      </button>
    </div>
  )
}

function FieldRow({ field, disabled, onSave }: { field: Field; disabled: boolean; onSave: (value: string) => void }) {
  const [value, setValue] = useState(field.value)
  useEffect(() => setValue(field.value), [field.value])
  const long = field.kind === 'textarea'
  const fixed = field.kind === 'file'
  const commit = () => { if (value !== field.value) onSave(value) }
  return (
    <label style={{ display: 'grid', gap: 6 }}>
      <span>
        {field.label}{field.required && ' *'}{' '}
        {field.status === 'failed' ? (
          <span className="chip" style={{ marginLeft: 6 }}>The site did not accept this</span>
        ) : (
          <span className={field.status === 'draft' ? 'chip' : 'm'} style={field.status === 'draft' ? { marginLeft: 6 } : undefined}>
            {SOURCE[field.source] ?? field.source}
          </span>
        )}
      </span>
      {fixed ? <span className="m">{field.value} (edit below)</span>
        : field.options?.length ? (
          <select className="f" value={value} disabled={disabled} onChange={event => { setValue(event.target.value); onSave(event.target.value) }}>
            {(!value || !field.options.includes(value)) && (
              <option value={value} disabled>
                {value ? `“${value}” is not one of the choices — pick one` : 'Choose one'}
              </option>
            )}
            {!field.required && value !== '' && <option value="">—</option>}
            {field.options.map(option => <option key={option}>{option}</option>)}
          </select>
        ) : long ? (
          <textarea className="f" style={{ height: 140 }} value={value} disabled={disabled} onChange={event => setValue(event.target.value)} onBlur={commit} />
        ) : field.kind === 'checkbox' ? (
          <span className="m">{field.value === 'yes' ? 'Ticked' : 'Not ticked'}</span>
        ) : (
          <input className="f" value={value} disabled={disabled} onChange={event => setValue(event.target.value)} onBlur={commit} />
        )}
      {field.note && <span className="m">{field.note}</span>}
    </label>
  )
}

function DocEditor({ kind, appId, document, title, disabled, onSave, onRegenerate }: {
  kind: 'cv' | 'cover_letter'
  appId: string
  document: NonNullable<Detail['documents']['cv']>
  title: string
  disabled: boolean
  onSave: (content: string) => void
  onRegenerate: () => void
}) {
  const [text, setText] = useState(document.content)
  const [downloading, setDownloading] = useState(false)
  const name = kind === 'cv' ? 'Tailored CV' : 'Cover letter'
  const edited = text !== document.content

  async function download() {
    // Unsaved edits are not in the stored PDF, so print what is on screen.
    if (edited) {
      printDocument(text, title, kind === 'cover_letter')
      return
    }
    setDownloading(true)
    try {
      const blob = await documentPdf(appId, kind, document.version)
      if (blob) savePdf(blob, title)
      else printDocument(text, title, kind === 'cover_letter')
    } finally {
      setDownloading(false)
    }
  }

  return (
    <div className="panel">
      <b>{name}</b> <span className="m">version {document.version} · {document.origin === 'original' ? 'your original CV' : document.origin.replace(/_/g, ' ')}</span>
      {document.notes.map(note => <p key={note} className="m" style={{ marginTop: 6 }}>{note}</p>)}
      <textarea className="f" style={{ height: 320, fontFamily: 'inherit' }} value={text} disabled={disabled} onChange={event => setText(event.target.value)} aria-label={`${name} text`} />
      <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap' }}>
        <button className="chip" disabled={disabled || !edited || !text.trim()} onClick={() => onSave(text)}>Save as new version</button>
        <button className="chip" disabled={!text.trim() || downloading} onClick={() => void download()}>Download PDF</button>
        <button className="chip" disabled={disabled} onClick={onRegenerate}>Regenerate</button>
      </div>
      <p className="m" style={{ marginTop: 10 }}>
        {edited
          ? 'You have unsaved edits, so Download opens the print dialog — choose “Save as PDF”. Save a new version to keep the layout.'
          : `For a CV built from your uploaded DOCX, Download gives you the exact PDF that was sent to the employer. Other documents open the print dialog — choose “Save as PDF”. Earlier versions are kept (${document.versions.length} so far).`}
      </p>
    </div>
  )
}

function savePdf(blob: Blob, title: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  const safe = title.replace(/[\\/:*?"<>|]+/g, ' ').trim() || 'Document'
  link.href = url
  link.download = `${safe}.pdf`
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function escapeHtml(value: string) {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

/** Render the small Markdown subset used by the generated documents. */
function documentHtml(text: string, title: string, letter: boolean) {
  const parts: string[] = []
  const closing = /^(best regards|kind regards|warm regards|yours sincerely|yours faithfully|sincerely|regards),?$/i
  const lines = text.split('\n')
  let inList = false
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i].trimEnd()
    const item = line.startsWith('- ')
    if (inList && !item) {
      parts.push('</ul>')
      inList = false
    }
    if (item) {
      if (!inList) {
        parts.push('<ul>')
        inList = true
      }
      parts.push(`<li>${escapeHtml(line.slice(2))}</li>`)
      continue
    }
    if (!line) continue
    const heading = /^(#{1,3}) (.*)$/.exec(line)
    if (heading) {
      const level = heading[1].length
      parts.push(`<h${level}>${escapeHtml(heading[2])}</h${level}>`)
      continue
    }
    const italic = /^_(.*)_$/.exec(line)
    if (italic) {
      parts.push(`<p><i>${escapeHtml(italic[1])}</i></p>`)
      continue
    }
    if (letter && closing.test(line)) {
      const name = (lines[i + 1] ?? '').trim()
      if (name) {
        i++
        parts.push(`<p class="signoff">${escapeHtml(line)}<br>${escapeHtml(name)}</p>`)
      } else {
        parts.push(`<p class="signoff">${escapeHtml(line)}</p>`)
      }
      continue
    }
    parts.push(`<p>${escapeHtml(line)}</p>`)
  }
  if (inList) parts.push('</ul>')
  let css =
    'body{font:10.5pt/1.4 Helvetica,Arial,sans-serif;color:#111;margin:0}'
    + 'h1{font-size:20pt;margin:0 0 4px}'
    + 'h2{font-size:12pt;border-bottom:1px solid #999;margin:14px 0 6px;text-transform:uppercase}'
    + 'h3{font-size:10.5pt;margin:8px 0 2px}'
    + 'p{margin:3px 0}'
    + 'ul{margin:2px 0 6px 18px;padding:0}'
    + '@page{margin:18mm 16mm}'
  if (letter) {
    css +=
      'body{font:11pt/1.6 Helvetica,Arial,sans-serif}'
      + 'p{margin:0 0 11px}'
      + 'p.signoff{margin-top:16px}'
      + '@page{margin:20mm 18mm}'
  }
  return `<!doctype html><html><head><meta charset="utf-8"><title>${escapeHtml(title)}</title><style>${css}</style></head><body>${parts.join('')}</body></html>`
}

function printDocument(text: string, title: string, letter: boolean) {
  const win = window.open('', '_blank')
  if (!win) {
    const blob = new Blob([text], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = `${title}.md`
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    return
  }
  win.document.open()
  win.document.write(documentHtml(text, title, letter))
  win.document.close()
  win.focus()
  window.setTimeout(() => win.print(), 250)
}

/**
 * Withdrawing is irreversible from the candidate's point of view, so it takes
 * a second, deliberate click. A browser confirm was too easy to accept by
 * accident (Enter accepts it), and the old "Cancel" label read like "close".
 */
function WithdrawButton({ busy, onWithdraw, label = 'Withdraw application', confirmLabel = 'Withdraw it', description = 'This stops Talentry and withdraws the application. Type WITHDRAW to confirm.' }: {
  busy: boolean
  onWithdraw: () => Promise<boolean>
  label?: string
  confirmLabel?: string
  description?: string
}) {
  const [confirming, setConfirming] = useState(false)
  const [typed, setTyped] = useState('')
  const ready = typed.trim().toUpperCase() === 'WITHDRAW'

  function close() {
    setConfirming(false)
    setTyped('')
  }

  if (!confirming) {
    return (
      <button type="button" className="chip" style={{ marginTop: 12 }} disabled={busy} onClick={() => setConfirming(true)}>
        {label}
      </button>
    )
  }
  return (
    <div style={{ display: 'grid', gap: 10, marginTop: 12 }}>
      <p className="m" style={{ margin: 0 }}>
        {description}
      </p>
      <input
        className="f"
        value={typed}
        onChange={(event) => setTyped(event.target.value)}
        placeholder="Type WITHDRAW"
        autoComplete="off"
        spellCheck={false}
        style={{ maxWidth: 260 }}
      />
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12 }}>
        <button type="button" className="btn" style={{ width: 'auto', padding: '0 24px' }}
          disabled={busy || !ready}
          onClick={() => { void onWithdraw().then(ok => { if (ok) close() }) }}>
          {confirmLabel}
        </button>
        <button type="button" className="chip" disabled={busy} onClick={close}>Keep it</button>
      </div>
    </div>
  )
}
