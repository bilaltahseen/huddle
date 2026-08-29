import type { Job, Recap } from '../api/client';

type Props = {
  recap: Recap | null;
  job: Job | null;
  onSeek: (segmentId: string) => void;
};

/** The recap. Every claim carries its citations, and clicking one seeks the
 *  audio to the moment it came from — that is what makes the notes checkable
 *  rather than something you have to take on faith. */
export default function RecapPanel({ recap, job, onSeek }: Props) {
  const working = job?.status === 'queued' || job?.status === 'running';

  return (
    <aside className="sidebar">
      <h2>Recap</h2>

      {job?.status === 'failed' && (
        <p className="error-text">{job.error ?? 'The recap could not be written.'}</p>
      )}

      {working && (
        <div className="job">
          <div className="job-row">
            <span>{job?.stage ?? 'Writing recap'}</span>
            <span className="job-count">{job?.progress ?? 0}%</span>
          </div>
          <div className="job-bar">
            <div className="job-fill" style={{ width: `${job?.progress ?? 0}%` }} />
          </div>
        </div>
      )}

      {!recap && !working && job?.status !== 'failed' && (
        <p className="muted-text">
          The recap is written automatically once the transcript is ready.
        </p>
      )}

      {recap && (
        <div className="recap">
          <p className="recap-summary">{recap.summary}</p>

          <Section title="Decisions" empty="Nothing was settled in this meeting.">
            {(recap.decisions ?? []).map((d, i) => (
              <li key={i} className="recap-item">
                <span>{d.text}</span>
                <Cites ids={d.segment_ids} onSeek={onSeek} />
              </li>
            ))}
          </Section>

          <Section title="Action items" empty="No actions were assigned.">
            {(recap.action_items ?? []).map((a, i) => (
              <li key={i} className="recap-item">
                <span>{a.text}</span>
                <span className="recap-attrs">
                  {/* Unassigned is a real outcome, not a gap to fill in. */}
                  <span className="recap-owner" data-unassigned={!a.owner}>
                    {a.owner ?? 'Unassigned'}
                  </span>
                  {a.due && <span className="recap-due">{a.due}</span>}
                </span>
                <Cites ids={a.segment_ids} onSeek={onSeek} />
              </li>
            ))}
          </Section>

          <Section title="Open questions" empty="Nothing was left open.">
            {(recap.open_questions ?? []).map((q, i) => (
              <li key={i} className="recap-item">
                <span>{q.text}</span>
                <Cites ids={q.segment_ids} onSeek={onSeek} />
              </li>
            ))}
          </Section>
        </div>
      )}
    </aside>
  );
}

function Section({
  title,
  empty,
  children,
}: {
  title: string;
  empty: string;
  children: React.ReactNode[];
}) {
  return (
    <section className="recap-section-block">
      <h3>{title}</h3>
      {children.length === 0 ? (
        <p className="muted-text small">{empty}</p>
      ) : (
        <ul className="recap-list">{children}</ul>
      )}
    </section>
  );
}

function Cites({ ids, onSeek }: { ids: string[]; onSeek: (id: string) => void }) {
  return (
    <span className="cites">
      {ids.map((id, i) => (
        <button
          key={id}
          className="cite"
          onClick={() => onSeek(id)}
          title="Jump to this moment in the recording"
        >
          {i + 1}
        </button>
      ))}
    </span>
  );
}
