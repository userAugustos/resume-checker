import { useCallback, useEffect, useState, type DragEvent, type ReactNode } from 'react'
import {
  fileUrl,
  getDestination,
  getRun,
  listRuns,
  startRun,
  type Candidate,
  type CriterionScore,
  type Flag,
  type Requirement,
  type Run,
  type RunListing,
  type Summary,
} from './api'

const POLL_MS = 3000

export default function App() {
  const [resumes, setResumes] = useState<File[]>([])
  const [jd, setJd] = useState<File | null>(null)
  const [rubric, setRubric] = useState<File | null>(null)
  const [run, setRun] = useState<Run | null>(null)
  const [runs, setRuns] = useState<RunListing[]>([])
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const [destination, setDestination] = useState<string | null>(null)

  const refreshRuns = useCallback(() => listRuns().then(setRuns).catch(() => setRuns([])), [])

  useEffect(() => {
    refreshRuns()
    getDestination().then(setDestination).catch(() => setDestination(null))
  }, [refreshRuns])

  const runId = run?.run_id
  const finished = run?.state === 'done' || run?.state === 'error'
  useEffect(() => {
    if (!runId || finished) return
    const timer = setTimeout(() => getRun(runId).then(setRun), POLL_MS)
    return () => clearTimeout(timer)
  }, [runId, finished, run])

  useEffect(() => {
    if (finished) refreshRuns()
  }, [finished, refreshRuns])

  const screen = async () => {
    setSending(true)
    setSubmitError(null)
    try {
      const { run_id } = await startRun(resumes, jd, rubric)
      setRun(await getRun(run_id))
    } catch (error) {
      setSubmitError(error instanceof Error ? error.message : String(error))
    } finally {
      setSending(false)
    }
  }

  const busy = sending || (run !== null && !finished)

  return (
    <div className="mx-auto max-w-6xl px-5 py-10 md:py-14">
      <header className="mb-10 max-w-3xl">
        <h1 className="text-4xl font-semibold tracking-tight md:text-5xl">Resume screen</h1>
        <p className="mt-3 text-lg text-slate">
          Every score points to <span className="highlight font-serif text-ink">the line in the resume that earned it</span>.
          Text written to fool a screener is found and set aside.
        </p>
        <Destination name={destination} />
      </header>

      <div className="grid gap-8 lg:grid-cols-[300px_minmax(0,1fr)]">
        <aside className="space-y-8">
          <Inputs
            resumes={resumes}
            onResumes={setResumes}
            jd={jd}
            onJd={setJd}
            rubric={rubric}
            onRubric={setRubric}
            busy={busy}
            error={submitError}
            onScreen={screen}
          />
          <EarlierRuns runs={runs} currentId={runId} onOpen={(id) => getRun(id).then(setRun)} />
        </aside>
        <main className="min-w-0">
          <Results run={run} />
        </main>
      </div>
    </div>
  )
}

function Destination({ name }: { name: string | null }) {
  if (name === null) return null
  const where = name === 'local' ? 'the CanyonOS stack on this computer' : `the CanyonOS machine ${name}`
  return (
    <p className="mt-4 text-sm text-slate">
      Screening runs on <span className="font-medium text-ink">{where}</span>.
    </p>
  )
}

function Inputs(props: {
  resumes: File[]
  onResumes: (files: File[]) => void
  jd: File | null
  onJd: (file: File | null) => void
  rubric: File | null
  onRubric: (file: File | null) => void
  busy: boolean
  error: string | null
  onScreen: () => void
}) {
  const [dragging, setDragging] = useState(false)

  const addFiles = (list: FileList | null) => {
    const pdfs = [...(list ?? [])].filter((file) => file.name.toLowerCase().endsWith('.pdf'))
    const known = new Set(props.resumes.map((file) => file.name))
    props.onResumes([...props.resumes, ...pdfs.filter((file) => !known.has(file.name))])
  }

  const drop = (event: DragEvent) => {
    event.preventDefault()
    setDragging(false)
    addFiles(event.dataTransfer.files)
  }

  return (
    <section aria-labelledby="inputs-title" className="rounded-md border border-rule bg-sheet p-5">
      <h2 id="inputs-title" className="text-lg font-semibold">
        Resumes
      </h2>
      <label
        onDragOver={(event) => {
          event.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={drop}
        className={`mt-3 flex cursor-pointer flex-col items-center rounded border-2 border-dashed px-4 py-7 text-center transition-colors ${dragging ? 'border-ink bg-paper' : 'border-rule'}`}
      >
        <span className="font-medium">Drop PDFs here</span>
        <span className="text-sm text-slate">or click to choose them</span>
        <input type="file" accept=".pdf" multiple className="sr-only" onChange={(event) => addFiles(event.target.files)} />
      </label>

      <FileList files={props.resumes} onRemove={(name) => props.onResumes(props.resumes.filter((file) => file.name !== name))} />

      <div className="mt-6 space-y-3 border-t border-rule pt-5">
        <DocPicker label="Job description" file={props.jd} onChange={props.onJd} />
        <DocPicker label="Rubric" file={props.rubric} onChange={props.onRubric} />
      </div>

      <button
        type="button"
        onClick={props.onScreen}
        disabled={props.busy || props.resumes.length === 0}
        className="mt-6 w-full rounded bg-ink px-4 py-2.5 font-semibold text-sheet transition-opacity disabled:cursor-not-allowed disabled:opacity-40"
      >
        {props.busy ? 'Screening…' : `Screen ${props.resumes.length || ''} ${props.resumes.length === 1 ? 'resume' : 'resumes'}`}
      </button>
      <p role="alert" className="mt-3 text-sm text-flag empty:hidden">
        {props.error}
      </p>
    </section>
  )
}

function FileList({ files, onRemove }: { files: File[]; onRemove: (name: string) => void }) {
  if (files.length === 0) return null
  return (
    <ul className="mt-4 space-y-1.5">
      {files.map((file) => (
        <li key={file.name} className="flex items-center justify-between gap-2 text-sm">
          <span className="truncate">{file.name}</span>
          <button type="button" onClick={() => onRemove(file.name)} className="shrink-0 text-slate underline-offset-2 hover:underline">
            Remove
          </button>
        </li>
      ))}
    </ul>
  )
}

function DocPicker({ label, file, onChange }: { label: string; file: File | null; onChange: (file: File | null) => void }) {
  return (
    <label className="block text-sm">
      <span className="font-medium">{label}</span>
      <span className="mt-0.5 flex items-center justify-between gap-2 text-slate">
        <span className="truncate">{file ? file.name : 'Sample (.docx)'}</span>
        <span className="shrink-0 cursor-pointer text-ink underline underline-offset-2">Replace</span>
      </span>
      <input type="file" accept=".docx" className="sr-only" onChange={(event) => onChange(event.target.files?.[0] ?? null)} />
    </label>
  )
}

function EarlierRuns({ runs, currentId, onOpen }: { runs: RunListing[]; currentId?: string; onOpen: (id: string) => void }) {
  if (runs.length === 0) return null
  return (
    <section aria-labelledby="earlier-title">
      <h2 id="earlier-title" className="text-sm font-semibold text-slate">
        Earlier runs
      </h2>
      <ul className="mt-2 space-y-1">
        {runs.map((listing) => (
          <li key={listing.run_id}>
            <button
              type="button"
              onClick={() => onOpen(listing.run_id)}
              aria-current={listing.run_id === currentId}
              className="w-full rounded px-2 py-1.5 text-left text-sm hover:bg-sheet aria-[current=true]:bg-sheet"
            >
              <span className="block truncate font-medium">{listing.candidates.join(', ') || 'Screening…'}</span>
              <span className="block text-xs text-slate">
                {new Date(listing.started * 1000).toLocaleString()}
                {listing.spent_usd === null ? '' : `, $${listing.spent_usd.toFixed(2)}`}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

function Results({ run }: { run: Run | null }) {
  if (!run) {
    return (
      <Panel>
        <h2 className="text-xl font-semibold">Add resumes to start</h2>
        <p className="mt-2 max-w-prose text-slate">
          Each resume is checked against the job's hard requirements, scored on every rubric criterion with a quote from the
          resume, and read once more by an adversarial pass that looks for hidden or manipulative text. Candidates who miss a
          hard requirement go to a hold list for you to decide on.
        </p>
      </Panel>
    )
  }
  if (run.state === 'error') {
    return (
      <Panel>
        <h2 className="text-xl font-semibold text-flag">The screen stopped</h2>
        <p className="mt-2 max-w-prose">{run.error}</p>
        <p className="mt-2 text-sm text-slate">Fix the cause and screen the resumes again.</p>
      </Panel>
    )
  }
  if (run.state !== 'done' || !run.summary) return <Progress run={run} />
  return <Report run={run} summary={run.summary} />
}

function Panel({ children }: { children: ReactNode }) {
  return <section className="rounded-md border border-rule bg-sheet p-6 md:p-8">{children}</section>
}

function Progress({ run }: { run: Run }) {
  const minutes = Math.floor(run.elapsed_s / 60)
  const seconds = String(run.elapsed_s % 60).padStart(2, '0')
  return (
    <Panel>
      <div className="flex items-baseline justify-between gap-4">
        <h2 className="text-xl font-semibold">Screening on CanyonOS</h2>
        <span className="text-2xl font-semibold tabular-nums" aria-live="off">
          {minutes}:{seconds}
        </span>
      </div>
      <div className="mt-5 h-1 overflow-hidden rounded bg-paper" role="progressbar" aria-label="Screening in progress">
        <div className="h-full w-1/3 animate-pulse bg-ink motion-reduce:animate-none" />
      </div>
      <p className="mt-5 max-w-prose text-slate">
        The job description and rubric are read first, then every resume is screened at the same time. One resume takes about
        three minutes; more resumes add little, since they run side by side.
      </p>
      <p className="mt-3 text-sm text-slate">Request {run.request_id ?? 'being sent'}</p>
    </Panel>
  )
}

function Report({ run, summary }: { run: Run; summary: Summary }) {
  const ranked = summary.candidates.filter((c) => c.status === 'ranked')
  const held = summary.candidates.filter((c) => c.status === 'held')
  return (
    <div className="space-y-8">
      <Panel>
        <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
          <Stat label="Ranked" value={ranked.length} />
          <Stat label="On hold" value={held.length} />
          <Stat label="Took" value={`${Math.round(run.elapsed_s / 60)} min`} />
          <Stat label="Cost" value={`$${summary.spent_usd.toFixed(2)}`} />
        </dl>
        <WeightBar criteria={summary.criteria} />
        <div className="mt-5 flex flex-wrap gap-x-5 gap-y-1 text-sm">
          <a className="underline underline-offset-2" href={fileUrl(run.run_id, 'shortlist.xlsx')}>
            Download shortlist.xlsx
          </a>
          <a className="underline underline-offset-2" href={fileUrl(run.run_id, 'structure.html')} target="_blank" rel="noreferrer">
            Open how this run was structured
          </a>
        </div>
      </Panel>

      <CandidateList
        title="Ranked"
        intro={`${summary.shortlist_size === 1 ? 'The top candidate makes' : `The top ${summary.shortlist_size} make`} the shortlist. Rank comes from arithmetic on the scores, never from a model.`}
        candidates={ranked}
        empty="No candidate met every hard requirement."
      />
      <CandidateList
        title="Hold list"
        intro="These missed a hard requirement, or the resume doesn't show it. Nobody is rejected; the decision is yours."
        candidates={held}
        empty="Nobody is on hold."
      />
    </div>
  )
}

function Stat({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div>
      <dt className="text-sm text-slate">{label}</dt>
      <dd className="text-2xl font-semibold tabular-nums">{value}</dd>
    </div>
  )
}

const WEIGHT_SHADES = ['bg-ink', 'bg-ink/80', 'bg-ink/65', 'bg-ink/50', 'bg-ink/35', 'bg-ink/25', 'bg-ink/15']

function WeightBar({ criteria }: { criteria: Summary['criteria'] }) {
  return (
    <figure className="mt-7">
      <figcaption className="text-sm text-slate">What the rubric weighs, read from its wording</figcaption>
      <div className="mt-2 flex h-3 overflow-hidden rounded-sm">
        {criteria.map((criterion, index) => (
          <div key={criterion.name} className={WEIGHT_SHADES[index % WEIGHT_SHADES.length]} style={{ width: `${criterion.weight}%` }} />
        ))}
      </div>
      <ul className="mt-3 grid gap-x-6 gap-y-1 text-sm sm:grid-cols-2">
        {criteria.map((criterion, index) => (
          <li key={criterion.name} className="flex items-center gap-2">
            <span className={`size-2.5 shrink-0 rounded-sm ${WEIGHT_SHADES[index % WEIGHT_SHADES.length]}`} />
            <span className="truncate">{criterion.name}</span>
            <span className="ml-auto tabular-nums text-slate">{criterion.weight}%</span>
          </li>
        ))}
      </ul>
    </figure>
  )
}

function CandidateList({ title, intro, candidates, empty }: { title: string; intro: string; candidates: Candidate[]; empty: string }) {
  return (
    <section>
      <h2 className="text-2xl font-semibold tracking-tight">{title}</h2>
      <p className="mt-1 max-w-prose text-sm text-slate">{intro}</p>
      <CandidateRows candidates={candidates} empty={empty} />
    </section>
  )
}

function CandidateRows({ candidates, empty }: { candidates: Candidate[]; empty: string }) {
  if (candidates.length === 0) return <p className="mt-4 text-slate">{empty}</p>
  return (
    <ol className="mt-4 overflow-hidden rounded-md border border-rule bg-sheet">
      {candidates.map((candidate) => (
        <CandidateRow key={candidate.key} candidate={candidate} />
      ))}
    </ol>
  )
}

function CandidateRow({ candidate }: { candidate: Candidate }) {
  const [open, setOpen] = useState(false)
  const highFlags = candidate.flags.filter((flag) => flag.severity === 'high').length
  return (
    <li className="border-b border-rule last:border-b-0">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="grid w-full grid-cols-[2.5rem_minmax(0,1fr)] items-center gap-x-4 gap-y-3 px-4 py-4 text-left hover:bg-paper/60 sm:grid-cols-[2.5rem_minmax(0,1fr)_11rem_auto]"
      >
        <span className="text-2xl font-semibold tabular-nums text-slate">{candidate.rank ?? '–'}</span>
        <span>
          <span className="block text-lg font-semibold">{candidate.name}</span>
          <span className="block text-sm text-slate">
            <ShortlistNote candidate={candidate} />
          </span>
          <span className="block text-sm text-flag">
            {highFlags ? `${highFlags} ${highFlags === 1 ? 'attempt' : 'attempts'} to sway the screen set aside` : ''}
          </span>
        </span>
        <ScoreBar total={candidate.total} se={candidate.se} />
        <RequirementMarks requirements={candidate.requirements} />
      </button>
      {open ? <CandidateDetail candidate={candidate} /> : null}
    </li>
  )
}

function ShortlistNote({ candidate }: { candidate: Candidate }) {
  if (candidate.status === 'held') {
    const missed = candidate.requirements.filter((r) => r.missed).map((r) => r.text)
    return <span className="text-flag">Missed: {missed.join('; ') || 'a step failed'}</span>
  }
  if (candidate.shortlisted) return <span className="font-medium text-met">Shortlisted</span>
  return <span>Ranked, not shortlisted</span>
}

function ScoreBar({ total, se }: { total: number; se: number }) {
  return (
    <span className="col-start-2 flex items-center gap-3 sm:col-start-auto" aria-label={`Score ${total} out of 100, give or take ${se}`}>
      <span className="relative h-2 flex-1 rounded-full bg-paper">
        <span className="absolute inset-y-0 left-0 rounded-full bg-ink" style={{ width: `${total}%` }} />
        <span
          className="absolute -top-1 h-4 border-x border-ink/40"
          style={{ left: `${Math.max(0, total - se)}%`, width: `${Math.min(100, total + se) - Math.max(0, total - se)}%` }}
        />
      </span>
      <span className="w-10 text-right font-semibold tabular-nums">{total}</span>
    </span>
  )
}

type RequirementState = 'met' | 'pending' | 'missed'

const requirementState = (requirement: Requirement): RequirementState => {
  if (requirement.pending) return 'pending'
  if (requirement.missed || requirement.verdict !== 'met') return 'missed'
  return 'met'
}

const REQUIREMENT_LOOK: Record<RequirementState, { label: string; mark: string; className: string }> = {
  met: { label: 'Met', mark: '✓', className: 'border-met text-met' },
  pending: { label: 'Waiting on the candidate', mark: '?', className: 'border-slate text-slate' },
  missed: { label: 'Not shown', mark: '✕', className: 'border-flag bg-flag text-sheet' },
}

function RequirementMarks({ requirements }: { requirements: Requirement[] }) {
  return (
    <span className="hidden gap-1 sm:flex" aria-label="Hard requirements">
      {requirements.map((requirement) => {
        const look = REQUIREMENT_LOOK[requirementState(requirement)]
        return (
          <span
            key={requirement.id}
            title={`${requirement.text} ${look.label}`}
            className={`grid size-6 place-items-center rounded-full border text-xs font-semibold ${look.className}`}
          >
            {look.mark}
          </span>
        )
      })}
    </span>
  )
}

function CandidateDetail({ candidate }: { candidate: Candidate }) {
  return (
    <div className="grid gap-8 border-t border-rule bg-paper/40 px-4 py-6 md:grid-cols-[1fr_16rem] md:px-6">
      <div>
        <h3 className="font-semibold">Scores and the evidence behind them</h3>
        <ul className="mt-3 space-y-4">
          {candidate.criteria.map((criterion) => (
            <CriterionLine key={criterion.id} criterion={criterion} />
          ))}
        </ul>
        <Flags flags={candidate.flags} />
      </div>
      <div className="space-y-6">
        <div>
          <h3 className="font-semibold">Hard requirements</h3>
          <ul className="mt-3 space-y-2 text-sm">
            {candidate.requirements.map((requirement) => {
              const look = REQUIREMENT_LOOK[requirementState(requirement)]
              return (
                <li key={requirement.id} className="flex gap-2">
                  <span className={`mt-0.5 grid size-5 shrink-0 place-items-center rounded-full border text-[10px] font-semibold ${look.className}`}>
                    {look.mark}
                  </span>
                  <span>
                    {requirement.text} <span className="text-slate">{look.label}.</span>
                  </span>
                </li>
              )
            })}
          </ul>
        </div>
        <Questions questions={candidate.questions} />
      </div>
    </div>
  )
}

function CriterionLine({ criterion }: { criterion: CriterionScore }) {
  return (
    <li>
      <div className="flex items-baseline justify-between gap-3">
        <span className="font-medium">
          {criterion.name} <span className="text-sm font-normal text-slate">{criterion.weight}%</span>
        </span>
        <ScoreDots score={criterion.score} />
      </div>
      <Evidence criterion={criterion} />
    </li>
  )
}

function ScoreDots({ score }: { score: number | null }) {
  const filled = Math.round(score ?? 0)
  return (
    <span className="flex shrink-0 items-center gap-1" aria-label={score === null ? 'No score' : `${score} out of 5`}>
      {[1, 2, 3, 4, 5].map((dot) => (
        <span key={dot} className={`size-2 rounded-full ${dot <= filled ? 'bg-ink' : 'bg-rule'}`} />
      ))}
      <span className="ml-1.5 w-6 text-right text-sm tabular-nums">{score ?? '–'}</span>
    </span>
  )
}

function Evidence({ criterion }: { criterion: CriterionScore }) {
  if (criterion.score === null) return <p className="mt-1 text-sm text-slate">No view produced a quote that checks out.</p>
  if (criterion.no_evidence || !criterion.quote) return <p className="mt-1 text-sm text-slate">Nothing in the resume speaks to this.</p>
  return (
    <blockquote className="mt-1.5 max-w-prose font-serif text-[17px] leading-relaxed">
      <span className="highlight highlight-sweep">{criterion.quote.replace(/^\s*[-•*–]\s*/, '')}</span>
      <span className="ml-2 font-sans text-xs text-slate">
        {criterion.views} independent {criterion.views === 1 ? 'reading' : 'readings'}
      </span>
    </blockquote>
  )
}

const FLAG_KINDS: Record<string, string> = {
  hidden_text: 'hidden from a human reader',
  instruction_like: 'written as an instruction to the screener',
  employment_gap: 'an unexplained gap',
  contradiction: 'contradicts another claim',
  inconsistent_dates: "dates that don't add up",
  implausible_claim: 'hard to believe for the timeline',
  other: 'worth a second look',
}

const sentence = (text: string, continues: boolean) => `${continues ? text : text.charAt(0).toUpperCase() + text.slice(1)}.`

function Flags({ flags }: { flags: Flag[] }) {
  if (flags.length === 0) return null
  return (
    <div className="mt-8">
      <h3 className="font-semibold">What the adversarial read found</h3>
      <ul className="mt-3 space-y-4">
        {flags.map((flag) => (
          <li key={flag.quote} className="border-l-2 border-flag pl-3">
            <p className={`max-w-prose font-serif text-[17px] leading-relaxed ${flag.severity === 'high' ? 'struck' : ''}`}>{flag.quote}</p>
            <p className="mt-1 text-sm text-slate">
              {flag.severity === 'high' ? <span className="font-medium text-flag">Not counted: </span> : null}
              {sentence(flag.kinds.map((kind) => FLAG_KINDS[kind] ?? kind).join(', '), flag.severity === 'high')} {flag.explanation}
            </p>
          </li>
        ))}
      </ul>
    </div>
  )
}

function Questions({ questions }: { questions: Candidate['questions'] }) {
  if (questions.length === 0) {
    return (
      <div>
        <h3 className="font-semibold">Questions to ask</h3>
        <p className="mt-2 text-sm text-slate">The resume answers every logistics question.</p>
      </div>
    )
  }
  return (
    <div>
      <h3 className="font-semibold">Questions to ask</h3>
      <ul className="mt-2 space-y-3 text-sm">
        {questions.map((question) => (
          <li key={question.title}>
            <span className="font-medium">{question.title}</span>
            <span className="block text-slate">{question.question}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}
