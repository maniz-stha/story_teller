const api = '/api/v1';
const $ = (selector) => document.querySelector(selector);
let currentRun = null;
let currentRevision = null;
let shownVideo = '';
let shownStatus = null;
let submitting = false;
let youtubeConnected = false;
let youtubeConfigured = false;
function notice(message) { $('#notice').textContent = message; }
function partTime(ms) {
  const minutes = Math.floor(ms / 60000);
  const seconds = String(Math.floor(ms / 1000) % 60).padStart(2, '0');
  const fraction = String(ms % 1000).padStart(3, '0').replace(/0+$/, '');
  return `${minutes}:${seconds}${fraction ? '.' + fraction : ''}`;
}
let splitApproved = false;
let splitJob = null;
let splitSubmitting = false;
let suggested = [];

function renderPartRanges(parts) {
  const video = $('#video');
  const list = $('#split-parts');
  list.replaceChildren();
  let start = 0;
  for (const [i, part] of parts.entries()) {
    const end = part.end_ms;
    const link = document.createElement('a');
    link.href = `${video.currentSrc}#t=${start / 1000},${end / 1000}`;
    link.target = '_blank';
    link.rel = 'noopener';
    link.textContent = `Part ${i + 1} · ${partTime(end - start)} (${partTime(start)}–${partTime(end)})`;
    const item = document.createElement('li');
    item.append(link);
    if (part.ending) {
      const line = document.createElement('div');
      line.textContent = `Ends with: ${part.ending}`;
      item.append(line);
    }
    list.append(item);
    start = end;
  }
}
function readCutTimes(totalMs) {
  const value = $('#cut-times').value.trim();
  if (!value) throw new Error('Enter at least one cut time.');
  const cuts = value.split(',').map(text => {
    const match = /^(\d+):([0-5]\d)(?:\.(\d{1,3}))?$/.exec(text.trim());
    if (!match) throw new Error('Use minutes:seconds, for example 2:19.730.');
    return (Number(match[1]) * 60 + Number(match[2])) * 1000 + Number((match[3] || '').padEnd(3, '0'));
  });
  let start = 0;
  for (const end of [...cuts, totalMs]) {
    if (end - start < 34) throw new Error('Cut times must increase and fall inside the video, at least one frame apart.');
    if (end - start > 180000) throw new Error('Each part must be at most 3:00. Adjust a cut or add another.');
    start = end;
  }
  return cuts;
}

function updateCutEditor() {
  const totalMs = Math.ceil($('#video').duration * 1000);
  const button = $('#start-split');
  button.disabled = true;
  if (!splitApproved || !Number.isFinite(totalMs)) return;
  try {
    const cuts = readCutTimes(totalMs);
    const ends = [...cuts, totalMs];
    renderPartRanges(ends.map(end => suggested.find(part => part.end_ms === end) || {end_ms:end}));
    $('#cut-feedback').textContent = '';
    button.disabled = splitSubmitting || ['queued', 'running'].includes(splitJob?.status);
  } catch (error) {
    $('#split-parts').replaceChildren();
    $('#cut-feedback').textContent = error.message;
  }
}

function showExportStatus() {
  const list = $('#split-downloads');
  list.replaceChildren();
  const status = $('#split-status');
  status.textContent = '';
  if (!splitApproved || !splitJob) return;
  if (splitJob.status === 'complete') {
    status.textContent = 'Download split videos';
    let start = 0;
    for (const [i, end] of [...splitJob.cuts_ms, splitJob.duration_ms].entries()) {
      const link = document.createElement('a');
      link.href = `${api}/runs/${currentRun}/revisions/${currentRevision}/splits/${splitJob.id}/parts/${i + 1}`;
      link.download = '';
      link.textContent = `Download Part ${i + 1} (${partTime(start)}–${partTime(end)})`;
      const item = document.createElement('li');
      item.append(link);
      list.append(item);
      start = end;
    }
  } else {
    status.textContent = splitJob.error || (splitJob.status === 'queued' ? 'Split queued.' : 'Splitting video…');
  }
}

async function showSplitPreview() {
  const video = $('#video');
  const panel = $('#split-preview');
  const long = video.duration > 180;
  panel.hidden = !Number.isFinite(video.duration) || !video.currentSrc || (!long && !splitApproved);
  panel.open = !panel.hidden && (long || Boolean(splitJob));
  $('#split-parts').replaceChildren();
  $('#split-editor').hidden = true;
  $('#start-split').disabled = true;
  suggested = [];
  if (panel.hidden) return;
  const source = video.currentSrc;
  const totalMs = Math.ceil(video.duration * 1000);
  const summary = $('#split-summary');
  const note = $('#split-note');
  summary.textContent = long ? `Preview suggested parts · ${partTime(totalMs)} total` : 'Split video into parts';
  note.textContent = long ? 'Finding sentence endings…' : '';
  if (long) {
    try {
      const parts = await request(`/runs/${currentRun}/revisions/${currentRevision}/suggested-parts?duration_ms=${totalMs}`);
      if (source !== video.currentSrc) return;
      suggested = parts;
      if (parts.length) {
        summary.textContent = `Preview suggested parts · ${parts.length} parts · ${partTime(totalMs)} total`;
        note.textContent = splitApproved ? 'Use the suggested times or edit them, preview each range, then start the split.' : 'Approve this video to download the full MP4 or split it into parts.';
        renderPartRanges(parts);
      } else {
        note.textContent = 'The timed captions have too few confirmed sentence endings for automatic cuts.';
      }
    } catch (error) {
      if (source !== video.currentSrc) return;
      note.textContent = `Could not load suggested parts. ${error.message}`;
    }
  }
  $('#split-editor').hidden = !splitApproved;
  if (splitApproved) {
    const cuts = splitJob?.cuts_ms || suggested.slice(0,-1).map(part => part.end_ms);
    $('#cut-times').value = cuts.map(partTime).join(', ');
    updateCutEditor();
  }
}
$('#cut-times').oninput = updateCutEditor;
$('#start-split').onclick = async () => {
  if ($('#start-split').disabled || !splitApproved || splitSubmitting) return;
  const runId = currentRun;
  const number = currentRevision;
  let failure = '';
  try {
    const cuts = readCutTimes(Math.ceil($('#video').duration * 1000));
    splitSubmitting = true;
    $('#start-split').disabled = true;
    await request(`/runs/${runId}/revisions/${number}/splits`, {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({cuts_ms:cuts})
    });
    await refresh();
  } catch (error) {
    failure = error.message;
  } finally {
    splitSubmitting = false;
    if (runId === currentRun && number === currentRevision) {
      updateCutEditor();
      if (failure) $('#cut-feedback').textContent = failure;
    }
  }
};
$('#video').onloadedmetadata = showSplitPreview;
$('#video').onemptied = showSplitPreview;
$('#video').onerror = () => { $('#split-preview').hidden = true; };
async function request(path, options = {}) {
  const response = await fetch(api + path, options);
  if (!response.ok) {
    let body = await response.json().catch(() => ({}));
    throw new Error(body.detail?.message || JSON.stringify(body.detail) || `HTTP ${response.status}`);
  }
  return response.status === 204 ? null : response.json();
}
function payload() {
  const form = $('#settings');
  return {
    story_format: form.story_format.value, theme: form.theme.value, custom_theme: form.custom_theme.value || null,
    target_duration: Number(form.target_duration.value), narration_speed: Number(form.narration_speed.value),
    tone: form.tone.value || null, perspective: form.perspective.value, audience: form.audience.value,
    language: form.language.value, premise: form.premise.value, avoid: form.avoid.value,
    writing_model: form.writing_model.value, evaluation_model: form.evaluation_model.value,
    posting_model: form.posting_model.value
  };
}
function updateFormat() {
  const animated = $('#settings').story_format.value === 'animated_dialogue';
  for (const id of ['pace-setting', 'library-setting', 'upload-setting']) $('#'+id).hidden = animated;
  $('#animation-note').hidden = !animated;
}
$('#settings [name="story_format"]').onchange = updateFormat;
function loadSettings(data) {
  const form = $('#settings');
  for (const [key, value] of Object.entries(data)) {
    if (form[key]) form[key].value = value ?? '';
  }
  updateFormat();
}
async function models() {
  const options = await request('/models');
  for (const name of ['writing_model', 'evaluation_model', 'posting_model']) {
    $(`#settings [name="${name}"]`).replaceChildren(...options.map(item =>
      new Option(`${item.model} · ${item.provider === 'openai' ? 'OpenAI' : item.provider[0].toUpperCase() + item.provider.slice(1)}`, item.id)));
  }
}
async function clips() {
  const items = await request('/clips');
  const chosen = $('#library-clip').value;
  $('#library-clip').replaceChildren(new Option('Random from library', ''), ...items.map(item =>
    new Option(`${item.name} · ${item.duration.toFixed(1)}s`, item.id)));
  $('#library-clip').value = items.some(item => item.id === chosen) ? chosen : '';
  $('#library-clip').disabled = false;
  $('#clips').replaceChildren(...items.map(item => {
    const li = document.createElement('li');
    li.textContent = `${item.name} · ${item.width}×${item.height}, ${item.duration.toFixed(1)}s `;
    const remove = document.createElement('button'); remove.textContent = 'Remove';
    remove.onclick = () => act(async () => { await request(`/clips/${item.id}`, {method:'DELETE'}); await clips(); });
    li.append(remove); return li;
  }));
}
async function runs(selectLatestReview = false) {
  const items = await request('/runs');
  const select = $('#runs');
  const stages = {queued:'Queued for the worker', working:'Starting', writing:'Writing story (1 of 6)', evaluating:'Evaluating story (2 of 6)', narrating:'Recording narration (3 of 6)', timing:'Timing subtitles (4 of 6)', rendering:'Rendering video (5 of 6)', copy:'Writing posting copy (6 of 6)'};
  const active = items.filter(item => stages[item.status]);
  if (!currentRun && active.length) currentRun = active[0].id;
  if (!currentRun && selectLatestReview) {
    currentRun = items.find(item => ['awaiting_story_approval', 'awaiting_review', 'approved'].includes(item.status))?.id;
  }
  const selected = currentRun || select.value;
  select.replaceChildren(new Option('Select a run', ''), ...items.map(item => new Option(`${item.title || item.theme} · ${item.status} · ${item.id.slice(0,8)}`, item.id)));
  select.value = selected;
  $('#generate').disabled = submitting || active.length > 0;
  const current = items.find(item => item.id === selected);
  $('#generation-progress').textContent = submitting ? 'Submitting video generation…' : active.length
    ? active.map(item => `${item.title || item.theme} · ${stages[item.status]} · ${item.id.slice(0,8)}`).join('\n')
    : current?.status === 'awaiting_story_approval' ? 'Story ready for approval before narration.'
    : current?.status === 'awaiting_review' ? 'Video ready for review.'
    : current?.status === 'failed' ? 'Generation failed. See Review for the reason and retry.'
    : 'No video generation in progress.';
}
function copyEditor(value) {
  const section = document.createElement('div'); section.className = 'copy-card';
  for (const key of ['title','caption','hashtags','pinned_comment']) {
    const label = document.createElement('label'); label.textContent = key.replace('_', ' ');
    const input = document.createElement(key === 'caption' || key === 'pinned_comment' ? 'textarea' : 'input'); input.dataset.field = key;
    input.value = key === 'hashtags' ? value[key].join(' ') : value[key] || ''; label.append(input); section.append(label);
  }
  return section;
}
async function refresh(selectLatestReview = false) {
  await runs(selectLatestReview);
  if (!currentRun) return;
  const runId = currentRun;
  const run = await request(`/runs/${runId}`);
  if (currentRun !== runId) return;
  $('#status').textContent = `Status: ${run.status}${run.error ? ' · ' + run.error : ''}`;
  const revision = run.revisions.at(-1);
  const previousJob = splitJob;
  splitJob = run.split_export || null;
  splitApproved = run.status === 'approved' && Boolean(revision?.id) && run.approved_revision_id === revision.id;
  if (revision && (currentRevision !== revision.number || run.status !== shownStatus || run.status === 'awaiting_review' && !shownVideo)) {
    const newRevision = currentRevision !== revision.number;
    currentRevision = revision.number;
    const detail = await request(`/runs/${currentRun}/revisions/${currentRevision}`);
    if (currentRun !== runId || currentRevision !== revision.number) return;
    $('#story-title').textContent = detail.model_info?.story_title || '';
    $('#story-meta').textContent = detail.model_info?.word_count ? `${detail.model_info.word_count} words · ${Math.round(detail.model_info.estimated_duration_seconds)} seconds estimated` : '';
    $('#story').textContent = detail.dialogue
      ? ['Plot', detail.dialogue.plan.plot.setup, detail.dialogue.plan.plot.turning_point,
         detail.dialogue.plan.plot.resolution,
         ...(detail.model_info?.cast_artwork ? ['Cast', ...detail.dialogue.plan.cast.map(
           person => `${person.name} · ${detail.model_info.cast_artwork[person.name]} artwork · ${person.voice.replaceAll('_',' ')} voice`
         )] : []), 'Dialogue',
         ...detail.dialogue.turns.map(turn => `${turn.speaker}${turn.emotion && turn.emotion !== 'neutral' ? ` (${turn.emotion})` : ''}: ${turn.text}`)].join('\n\n')
      : detail.story || '';
    $('#continuity-note').textContent = [detail.summary, detail.model_info?.visual_plan
      ? `Setting: ${detail.model_info.visual_plan.setting.replaceAll('_',' ')} · Props: ${detail.model_info.visual_plan.props.join(', ') || 'none'}`
      : ''].filter(Boolean).join('\n');
    $('#evaluation').textContent = (detail.evaluation?.reasons || []).join(' • ');
    shownStatus = run.status;
    $('#copy').replaceChildren(...(detail.posting_copy ? [copyEditor(detail.posting_copy)] : []));
    const publication = detail.youtube_publication;
    $('#youtube-result').textContent = publication?.status === 'published'
      ? `Published: https://www.youtube.com/watch?v=${publication.video_id}`
      : publication?.status === 'uploading' ? 'Upload interrupted. Use Publish to resume with the same visibility.'
      : publication?.status === 'uncertain' ? 'Upload outcome uncertain. Check YouTube Studio before another attempt.' : '';
    if (newRevision || publication?.privacy) $('#youtube-privacy').value = publication?.privacy || 'public';
    if (run.status === 'awaiting_review' || run.status === 'approved') {
      shownVideo = `${currentRun}-${currentRevision}`;
      $('#video').src = `${api}/runs/${currentRun}/video?preview=${Date.now()}`;
    } else {
      shownVideo = '';
      $('#video').removeAttribute('src'); $('#video').load();
    }
  }
  if (splitJob?.id !== previousJob?.id || splitJob?.status !== previousJob?.status) {
    showExportStatus();
    updateCutEditor();
  }
  $('#approve-story').disabled = run.status !== 'awaiting_story_approval';
  $('#approve').disabled = run.status !== 'awaiting_review';
  $('#revise-story').disabled = !['awaiting_story_approval', 'awaiting_review', 'approved'].includes(run.status);
  $('#revise-position').disabled = !['awaiting_review', 'approved'].includes(run.status);
  $('#save-copy').disabled = run.status !== 'awaiting_review';
  $('#retry').disabled = run.status !== 'failed';
  $('#delete-run').disabled = !['failed', 'awaiting_story_approval', 'awaiting_review', 'approved'].includes(run.status);
  $('#download').hidden = !run.approved_revision_id;
  $('#download').href = run.approved_revision_id ? `${api}/runs/${currentRun}/video?download=true` : '#';
  $('#download').textContent = run.approved_revision_id && run.status !== 'approved' ? 'Download previous approved video' : 'Download full video';
  $('#publish-youtube').disabled = !youtubeConnected || run.status !== 'approved' || run.approved_revision_id !== revision?.id || $('#youtube-result').textContent.startsWith('Published:');
}
async function youtubeStatus() {
  const status = await request('/youtube/status');
  youtubeConfigured = status.configured;
  youtubeConnected = status.connected;
  $('#youtube-connection').textContent = status.connected ? 'YouTube token saved. Reconnect if access has expired.' : status.configured ? 'Connect your YouTube channel before publishing.' : 'Set YouTube client credentials in .env or the server environment before connecting.';
  $('#connect-youtube').textContent = status.connected ? 'Reconnect YouTube' : 'Connect YouTube';
}
$('#connect-youtube').onclick = event => {
  if (!youtubeConfigured) {
    event.preventDefault();
    notice('Set YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in the project .env file or server environment, then refresh this page.');
  }
};
async function publishYoutube() {
  $('#publish-youtube').disabled = true;
  $('#youtube-result').textContent = 'Uploading to YouTube…';
  try {
    const result = await request(`/runs/${currentRun}/publish/youtube`, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({revision_no:currentRevision,privacy:$('#youtube-privacy').value})});
    $('#youtube-result').textContent = result.status === 'published' ? `Published: ${result.url}` : 'Upload in progress. Use Publish to resume.';
  } catch (error) {
    $('#youtube-result').textContent = error.message;
    throw error;
  } finally {
    $('#publish-youtube').disabled = $('#youtube-result').textContent.startsWith('Published:');
  }
}
async function act(action) { try { await action(); notice('Saved.'); } catch (error) { notice(error.message); } }
$('#save').onclick = () => act(async () => { await request('/settings', {method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload())}); });
$('#generate').onclick = async () => {
  if ($('#generate').disabled) return;
  submitting = true;
  $('#generate').disabled = true;
  $('#generation-progress').textContent = 'Submitting video generation…';
  try {
    const overrides = payload();
    const animated = overrides.story_format === 'animated_dialogue';
    let clipId = animated ? null : $('#library-clip').value || null;
    const file = animated ? null : $('#run-clip').files[0];
    if (file) {
      const form = new FormData(); form.append('file', file);
      clipId = (await request('/clips', {method:'POST', body:form})).id;
      await clips();
    }
    const run = await request('/runs', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({overrides,clip_id:clipId})});
    $('#run-clip').value = '';
    currentRun = run.id; currentRevision = null; shownVideo = ''; shownStatus = null; $('#publish-on-approve').checked = false;
    await refresh();
    notice('Video queued.');
  } catch (error) { notice(error.message); }
  finally { submitting = false; await runs().catch(error => notice(error.message)); }
};
$('#clip').onchange = () => act(async () => { const file = $('#clip').files[0]; if (!file) return; const form = new FormData(); form.append('file',file); await request('/clips',{method:'POST',body:form}); await clips(); });
$('#refresh-clips').onclick = () => act(clips);
window.addEventListener('focus', () => clips().catch(error => notice(error.message)));
$('#library-clip').onchange = () => { if ($('#library-clip').value) $('#run-clip').value = ''; };
$('#run-clip').onchange = () => { if ($('#run-clip').files.length) $('#library-clip').value = ''; };
$('#runs').onchange = () => {
  currentRun = $('#runs').value; currentRevision = null; shownVideo = ''; shownStatus = null;
  splitApproved = false; splitJob = null;
  $('#video').removeAttribute('src'); $('#video').load();
  $('#split-preview').hidden = true; $('#download').hidden = true;
  showExportStatus();
  $('#publish-on-approve').checked = false;
  act(refresh);
};
async function revise(kind, note) { await request(`/runs/${currentRun}/revisions`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind,note})}); currentRevision = null; shownVideo = ''; shownStatus = null; await refresh(); }
$('#revise-story').onclick = () => act(() => revise('story',$('#story-note').value));
$('#revise-position').onclick = () => act(() => revise('subtitle_position',$('#position-note').value));
$('#approve-story').onclick = () => act(async () => { await request(`/runs/${currentRun}/approve-story`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({revision_no:currentRevision})}); await refresh(); });
$('#approve').onclick = () => act(async () => { await request(`/runs/${currentRun}/approve`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({revision_no:currentRevision})}); await refresh(); if ($('#publish-on-approve').checked) await publishYoutube(); });
$('#publish-youtube').onclick = () => act(publishYoutube);
$('#retry').onclick = () => act(async () => { await request(`/runs/${currentRun}/retry`,{method:'POST'}); await refresh(); });
$('#delete-run').onclick = () => {
  if (!currentRun || !confirm('Permanently delete this story, all revisions, and generated files? Uploaded clips will be kept.')) return;
  return act(async () => {
    await request(`/runs/${currentRun}`, {method:'DELETE'});
    currentRun = null; currentRevision = null; shownVideo = ''; shownStatus = null;
    $('#runs').value = '';
    $('#status').textContent = 'No run selected.';
    $('#video').removeAttribute('src'); $('#video').load();
    for (const id of ['story-title', 'story-meta', 'story', 'continuity-note', 'evaluation']) $(`#${id}`).textContent = '';
    $('#copy').replaceChildren();
    $('#approve-story').disabled = true; $('#approve').disabled = true; $('#retry').disabled = true; $('#delete-run').disabled = true;
    $('#download').hidden = true; $('#download').href = '#';
    splitApproved = false; splitJob = null; showExportStatus();
    await runs();
  });
};
$('#save-copy').onclick = () => act(async () => { const section = $('.copy-card'); const field = key => section.querySelector(`[data-field="${key}"]`).value; const copy = {title:field('title'),caption:field('caption'),hashtags:field('hashtags').split(/\s+/).filter(Boolean),pinned_comment:field('pinned_comment')}; await request(`/runs/${currentRun}/revisions/${currentRevision}/posting-copy`,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(copy)}); });
Promise.all([request('/settings'),models(),clips(),youtubeStatus()]).then(async ([settings]) => { loadSettings(settings); await refresh(true); }).catch(error => notice(error.message));
setInterval(() => refresh().catch(error => notice(error.message)),3000);
