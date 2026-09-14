import { getApiUrl } from '../config';
// Beta API client.
//
// FIRST-PARTY. Two things every call needs and no caller should have to
// remember:
//   * credentials: 'include' — the session is an httpOnly cookie, so it is not
//     readable from JS and must be sent by the browser.
//   * X-CSRF-Token on mutations — the server refuses cookie-authenticated
//     POST/PUT/DELETE without it.
//
// No provider key or secret is ever stored client-side. The CSRF token is not
// a secret in the same sense: it is session-scoped, useless cross-origin, and
// exists only to prove the request came from our own page.

let csrfToken = null;

export function setCsrfToken(token) {
  csrfToken = token || null;
}

export function getCsrfToken() {
  return csrfToken;
}

class ApiError extends Error {
  constructor(status, code, message) {
    super(message || 'Request failed');
    this.status = status;
    this.code = code;
  }
}

async function request(path, { method = 'GET', body, isForm = false } = {}) {
  const headers = {};
  if (!isForm && body !== undefined) headers['Content-Type'] = 'application/json';
  if (csrfToken && method !== 'GET') headers['X-CSRF-Token'] = csrfToken;

  const url = getApiUrl(path);
  const res = await fetch(url, {
    method,
    headers,
    credentials: 'include',
    body: isForm ? body : body !== undefined ? JSON.stringify(body) : undefined,
  });

  if (res.status === 204) return null;

  let payload = null;
  try {
    payload = await res.json();
  } catch {
    payload = null;
  }

  if (!res.ok) {
    // The server shapes errors as { error: { code, message } }; validation
    // errors come back as FastAPI's { detail: [...] }.
    const err = payload?.error;
    throw new ApiError(
      res.status,
      err?.code || 'error',
      err?.message || (Array.isArray(payload?.detail)
        ? 'Please check the form and try again.'
        : payload?.detail) || `Request failed (${res.status})`,
    );
  }
  return payload;
}

export const api = {
  request,
  config: () => request('/api/config'),

  register: (email, password, invitationCode) =>
    request('/api/auth/register', {
      method: 'POST',
      body: { email, password, invitation_code: invitationCode },
    }),

  verifyEmail: (token) =>
    request('/api/auth/verify-email', { method: 'POST', body: { token } }),

  login: async (email, password) => {
    const out = await request('/api/auth/login', {
      method: 'POST',
      body: { email, password },
    });
    setCsrfToken(out.csrfToken);
    return out;
  },

  logout: async () => {
    const out = await request('/api/auth/logout', { method: 'POST' });
    setCsrfToken(null);
    return out;
  },

  me: () => request('/api/auth/me'),
  csrf: () => request('/api/auth/csrf'),
  entitlements: () => request('/api/entitlements'),
  toolCapability: (kind) => request(`/api/${kind}/capability`),
  createTool: (kind, body) => request(`/api/${kind}/generate`, { method: 'POST', body }),
  resetOwnCredits: () => request('/api/admin/credits/reset-self', { method: 'POST' }),

  // --- story drafts -------------------------------------------------------
  // None of these spends a credit. The story is written, read and edited
  // before anything is rendered, so a creator can change the opening without
  // having bought a video first.
  //
  // The script never travels in full in either direction: the server keeps the
  // authoritative story and sends back only what a creator can see and change.
  // Sending the whole thing would mean accepting the whole thing back.
  storyDraft: (body) => request('/api/faceless/story', { method: 'POST', body }),
  storyRead: (draftId) => request(`/api/faceless/story/${draftId}`),
  storyEdit: (draftId, body) =>
    request(`/api/faceless/story/${draftId}`, { method: 'PATCH', body }),

  upload: (file) => {
    const form = new FormData();
    form.append('file', file);
    return request('/api/uploads', { method: 'POST', body: form, isForm: true });
  },

  youtubeSource: (url, acknowledged) =>
    request('/api/sources/youtube', {
      method: 'POST',
      body: { url, acknowledged },
    }),

  createJob: (uploadId, idempotencyKey, options = {}) =>
    request('/api/process', {
      method: 'POST',
      body: {
        upload_id: uploadId,
        idempotency_key: idempotencyKey,
        target_clips: options.targetClips,
        clip_min_seconds: options.clipMinSeconds,
        clip_max_seconds: options.clipMaxSeconds,
      },
    }),

  jobs: () => request('/api/jobs'),
  status: (jobId) => request(`/api/status/${jobId}`),
  cancel: (jobId) => request(`/api/jobs/${jobId}/cancel`, { method: 'POST' }),
  deleteJob: (jobId) => request(`/api/jobs/${jobId}`, { method: 'DELETE' }),
  clips: () => request('/api/clips'),

  // A creator taking their own held export, unverified scenes and all. Their
  // own clip only — the server looks it up by owner, so another account's id
  // is a 404 rather than a decision. This is the moment credits are charged.
  releaseOwnClip: (clipId) =>
    request(`/api/clips/${clipId}/release`, { method: 'POST', body: {} }),

  // --- scene inspection (Phase 6.1 Read-Only) -----------------------------
  // Owner-scoped read-only scene manifest. Server looks up by owner.
  clipScenes: (clipId) => request(`/api/clips/${clipId}/scenes`),
  clipScenePreviewUrl: (clipId, beat, shot) =>
    getApiUrl(`/api/clips/${clipId}/scenes/${beat}/${shot}/preview`),
  clipScenePreviewBlob: (clipId, beat, shot) =>
    fetchScenePreviewBlob(clipId, beat, shot),

  // --- scene replacement (Phase 6.3 Creator Stock Replacement) ----------
  proposeSceneReplacement: (clipId, beat, shot, query = '') =>
    request(`/api/clips/${clipId}/scenes/${beat}/${shot}/replace/propose`, {
      method: 'POST',
      body: { query },
    }),
  commitSceneReplacement: (clipId, beat, shot, candidateId) =>
    request(`/api/clips/${clipId}/scenes/${beat}/${shot}/replace`, {
      method: 'POST',
      body: { candidateId },
    }),
  clipCandidatePreviewBlob: (clipId, beat, shot, candidateId) =>
    fetchCandidatePreviewBlob(clipId, beat, shot, candidateId),

  // --- scene review -------------------------------------------------------
  // Operator only. Every one of these is refused server-side for a normal
  // account; listing them here reflects that boundary, it does not create it.
  heldClips: () => request('/api/admin/clips/held'),
  reviewClip: (clipId) => request(`/api/admin/clips/${clipId}/review`),
  acceptScene: (clipId, beat, shot, note = '') =>
    request(`/api/admin/clips/${clipId}/scenes/${beat}/${shot}/accept`,
            { method: 'POST', body: { note } }),
  replaceScene: (clipId, beat, shot, query = '') =>
    request(`/api/admin/clips/${clipId}/scenes/${beat}/${shot}/replace`,
            { method: 'POST', body: { query } }),
  rerenderClip: (clipId) =>
    request(`/api/admin/clips/${clipId}/rerender`, { method: 'POST', body: {} }),
  releaseClip: (clipId, force = false) =>
    request(`/api/admin/clips/${clipId}/release`,
            { method: 'POST', body: { force } }),
  rejectClip: (clipId, note = '') =>
    request(`/api/admin/clips/${clipId}/reject`,
            { method: 'POST', body: { note } }),
};

// Clips are not public URLs. Both of these hit an authenticated, ownership
// checked endpoint and hand back a Blob URL, so the bytes never sit behind a
// guessable path.
async function fetchClipBlob(clipId, kind) {
  const url = getApiUrl(`/api/clips/${clipId}/${kind}`);
  const res = await fetch(url, {
    credentials: 'include',
  });
  if (!res.ok) throw new ApiError(res.status, 'download_failed', 'Could not fetch that clip.');
  return URL.createObjectURL(await res.blob());
}

async function fetchScenePreviewBlob(clipId, beat, shot) {
  const url = getApiUrl(`/api/clips/${clipId}/scenes/${beat}/${shot}/preview`);
  const res = await fetch(url, {
    credentials: 'include',
  });
  if (!res.ok) throw new ApiError(res.status, 'preview_failed', 'Could not fetch that scene preview.');
  return URL.createObjectURL(await res.blob());
}

async function fetchCandidatePreviewBlob(clipId, beat, shot, candidateId) {
  const url = getApiUrl(`/api/clips/${clipId}/scenes/${beat}/${shot}/candidate/${candidateId}/preview`);
  const res = await fetch(url, {
    credentials: 'include',
  });
  if (!res.ok) throw new ApiError(res.status, 'candidate_preview_failed', 'Could not fetch candidate preview.');
  return URL.createObjectURL(await res.blob());
}

export const clipPreviewUrl = (clipId) => fetchClipBlob(clipId, 'preview');
export const clipDownloadUrl = async (clipId) => getApiUrl(`/api/clips/${clipId}/download`);
export const clipExportUrl = (clipId, format) => fetchClipBlob(clipId, `export/${format}`);
export const clipScenePreviewBlob = (clipId, beat, shot) => fetchScenePreviewBlob(clipId, beat, shot);
export const clipCandidatePreviewBlob = (clipId, beat, shot, candidateId) => fetchCandidatePreviewBlob(clipId, beat, shot, candidateId);
export { ApiError };
