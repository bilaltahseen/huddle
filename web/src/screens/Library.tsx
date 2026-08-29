import { useEffect, useRef, useState } from 'react';
import { api, ApiError, type Meeting } from '../api/client';
import { formatDate, formatTime } from '../format';

type Props = { onOpen: (meetingId: string) => void };

export default function Library({ onOpen }: Props) {
  const [meetings, setMeetings] = useState<Meeting[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  async function refresh() {
    try {
      setMeetings(await api.listMeetings());
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not load your meetings.');
    }
  }

  useEffect(() => {
    refresh();
  }, []);

  async function upload(file: File) {
    setUploading(true);
    setError(null);
    try {
      const { meeting_id } = await api.upload(file, file.name.replace(/\.[^.]+$/, ''));
      onOpen(meeting_id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'That upload did not work.');
    } finally {
      setUploading(false);
    }
  }

  return (
    <div className="library">
      <h1 className="library-title">Meetings</h1>

      <div
        className="dropzone"
        data-dragging={dragging}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          const file = e.dataTransfer.files[0];
          if (file) upload(file);
        }}
      >
        <p className="dropzone-lead">
          {uploading ? 'Uploading…' : 'Drop a recording here'}
        </p>
        <p className="dropzone-sub">
          Audio only — wav, mp3, m4a, flac, ogg, opus, webm. Video files need their
          audio track exported first.
        </p>
        <button
          className="btn btn-primary"
          onClick={() => fileInput.current?.click()}
          disabled={uploading}
        >
          Choose a file
        </button>
        <input
          ref={fileInput}
          type="file"
          accept="audio/*"
          hidden
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) upload(file);
            e.target.value = '';
          }}
        />
      </div>

      {error && <p className="error-text">{error}</p>}

      {meetings === null ? (
        <p className="muted-text">Loading…</p>
      ) : meetings.length === 0 ? (
        <p className="muted-text">
          No meetings yet. Drop a recording above and the transcript starts writing itself.
        </p>
      ) : (
        <ul className="meeting-list">
          {meetings.map((meeting) => (
            <li key={meeting.id}>
              <button className="meeting-row" onClick={() => onOpen(meeting.id)}>
                <span className="meeting-row-title">{meeting.title}</span>
                <span className="meeting-row-meta">
                  {formatDate(meeting.created_at)}
                  {meeting.duration_ms ? ` · ${formatTime(meeting.duration_ms)}` : ''}
                </span>
                <span className="meeting-row-status" data-status={meeting.status}>
                  {meeting.status}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
