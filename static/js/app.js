let locationPin = null;
const practice = new URLSearchParams(location.search).get('practice') === '1';
const submitLabel = practice ? 'Submit practice report' : 'Submit fire report';
const touchInput = matchMedia('(pointer: coarse)');
const pinHint = () => touchInput.matches ? 'Tap the map to drop a pin' : 'Click the map to drop a pin';
let map = null;
let marker = null;
let nearestLine = null;
let nearestRequest = 0;
let directoryEmpty = false;
let gpsRequest = 0;
let media = null;
let previewUrl = null;
const mediaHint = byId('media-indicator').textContent;
let stream = null;
let starting = false;
let cameraRequest = 0;
let facingMode = 'environment';
let recorder = null;
let recordTimer = null;
let checking = false;
let sending = false;
let submissionId = null;
let lastSubmission = null;
const imageExtensions = /\.(jpe?g|png|webp|gif|heic|heif)$/i;
const videoExtensions = /\.(mp4|webm|mov|avi)$/i;

function fileKind(file) {
  if (imageExtensions.test(file.name) || /^image\/(jpeg|png|webp|gif|heic|heif)$/i.test(file.type)) return 'image';
  if (videoExtensions.test(file.name)) return 'video';
  return null;
}

function stopCitizenCamera() {
  cameraRequest++;
  starting = false;
  if (recorder?.state === 'recording') recorder.stop();
  if (recorder) resetRecording();
  stream?.getTracks().forEach(track => track.stop());
  stream = null;
  byId('cam-feed').srcObject = null;
  byId('cam-feed').style.display = 'none';
  byId('cam-controls').style.display = 'none';
  byId('cam-prompt').style.display = 'flex';
  byId('cam-zone').classList.toggle('active', Boolean(media));
  byId('btn-report').disabled = checking || sending;
  if (!media) byId('media-indicator').textContent = mediaHint;
}

function nativePhoto() {
  if (!sending && !checking && !stream) byId('native-camera').click();
}

function cameraFallback() {
  stopCitizenCamera();
  byId('native-fallback').hidden = false;
  byId('media-indicator').textContent = 'Live camera unavailable. Use the device camera or upload a file.';
  byId('native-fallback').focus();
}

async function startCitizenCamera() {
  if (starting || stream || sending || checking || media) return;
  if (!navigator.mediaDevices?.getUserMedia) {
    cameraFallback();
    nativePhoto();
    return;
  }
  byId('native-fallback').hidden = true;
  byId('media-indicator').textContent = 'Allow camera access or choose Upload file.';
  starting = true;
  const request = ++cameraRequest;
  let playbackTimeout;
  try {
    const next = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: facingMode }, width: { ideal: 1280 }, height: { ideal: 720 } },
      audio: false,
    });
    if (request !== cameraRequest) {
      next.getTracks().forEach(track => track.stop());
      return;
    }
    stream = next;
    byId('cam-zone').classList.add('active');
    byId('btn-report').disabled = true;
    byId('btn-capture').disabled = byId('btn-rec-start').disabled = true;
    byId('media-indicator').textContent = 'Take a photo, record a clip or close the camera to skip.';
    next.getVideoTracks()[0].onended = () => {
      if (request === cameraRequest) cameraFallback();
    };
    byId('cam-feed').srcObject = stream;
    byId('cam-feed').style.display = 'block';
    byId('cam-prompt').style.display = 'none';
    byId('cam-controls').style.display = 'flex';
    // Bring the preview into view before asking mobile browsers to play it.
    byId('cam-zone').scrollIntoView({ block: 'center' });
    playbackTimeout = setTimeout(() => {
      if (request === cameraRequest && starting) cameraFallback();
    }, 8000);
    await byId('cam-feed').play();
    if (request !== cameraRequest) return;
    byId('btn-capture').disabled = byId('btn-rec-start').disabled = false;
  } catch {
    if (request === cameraRequest) cameraFallback();
  } finally {
    clearTimeout(playbackTimeout);
    if (request === cameraRequest) starting = false;
  }
}

function flipCamera() {
  if (recorder?.state === 'recording' || starting) return;
  facingMode = facingMode === 'environment' ? 'user' : 'environment';
  stopCitizenCamera();
  startCitizenCamera();
}

function captureFrame() {
  const request = cameraRequest;
  const video = byId('cam-feed');
  if (!video.videoWidth || video.readyState < 2 || !stream) {
    showToast('Wait for the camera preview before taking a photo.', 'warning');
    return;
  }
  const canvas = byId('cam-snapshot');
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  byId('btn-capture').disabled = byId('btn-rec-start').disabled = true;
  try {
    canvas.getContext('2d').drawImage(video, 0, 0);
    canvas.toBlob(blob => {
      if (request !== cameraRequest) return;
      if (!blob) return cameraFallback();
      preview(new File([blob], 'capture.jpg', { type: 'image/jpeg' }), true);
    }, 'image/jpeg', 0.87);
  } catch {
    cameraFallback();
  }
}

function startVideoRecord() {
  if (!stream || recordTimer) return;
  const request = cameraRequest;
  if (!window.MediaRecorder?.isTypeSupported) {
    showToast('Video recording is unavailable in this browser.', 'warning');
    return;
  }
  const mimeType = ['video/webm;codecs=vp8', 'video/mp4', 'video/webm'].find(type => MediaRecorder.isTypeSupported(type));
  if (!mimeType) {
    showToast('This browser cannot record a supported video format.', 'warning');
    return;
  }
  const chunks = [];
  let bytes = 0;
  let tooLarge = false;
  let failed = false;
  try {
    recorder = new MediaRecorder(stream, { mimeType, videoBitsPerSecond: 2500000 });
    const activeRecorder = recorder;
    recorder.ondataavailable = ({ data }) => {
      if (activeRecorder !== recorder) return;
      bytes += data.size;
      if (bytes > 40 * 1024 * 1024) {
        tooLarge = true;
        stopVideoRecord();
      } else if (data.size && !tooLarge) {
        chunks.push(data);
        // Some browsers emit a header before any video frames are encoded.
        if (bytes > 1024 && activeRecorder.state === 'recording') {
          byId('btn-rec-stop').disabled = false;
          byId('rec-dot').textContent = 'Recording';
        }
      }
    };
    recorder.onstop = () => {
      if (activeRecorder !== recorder) return;
      resetRecording();
      if (request !== cameraRequest || failed) return;
      if (tooLarge) {
        showToast('The recording exceeds 40 MB. Try a shorter clip.', 'error');
      } else if (bytes > 1024) {
        const container = mimeType.split(';')[0];
        preview(new File(chunks, container === 'video/webm' ? 'recording.webm' : 'recording.mp4', { type: container }), true);
      } else {
        showToast('No video was captured. Please try again or upload a clip.', 'error');
      }
    };
    recorder.onerror = () => {
      if (activeRecorder !== recorder) return;
      failed = true;
      resetRecording();
      showToast('Recording failed. You can upload a video instead.', 'error');
    };
    recorder.start(250);
  } catch {
    resetRecording();
    showToast('Recording failed. You can upload a video instead.', 'error');
    return;
  }
  byId('btn-rec-start').style.display = 'none';
  byId('btn-capture').disabled = byId('btn-flip').disabled = true;
  byId('btn-rec-stop').style.display = 'flex';
  byId('btn-rec-stop').disabled = true;
  byId('rec-dot').textContent = 'Starting…';
  byId('rec-dot').classList.add('show');
  const start = performance.now();
  recordTimer = setInterval(() => {
    const seconds = Math.floor((performance.now() - start) / 1000);
    // Some devices buffer all frames until stop. Give slow encoders time to start.
    if (seconds >= 3 && recorder?.state === 'recording') {
      byId('btn-rec-stop').disabled = false;
      byId('rec-dot').textContent = 'Recording';
    }
    byId('rec-timer').textContent = `00:${String(seconds).padStart(2, '0')}`;
    if (seconds >= 30) stopVideoRecord();
  }, 250);
}

function resetRecording() {
  clearInterval(recordTimer);
  recordTimer = null;
  recorder = null;
  byId('rec-dot').classList.remove('show');
  byId('btn-rec-start').style.display = '';
  byId('btn-capture').disabled = byId('btn-flip').disabled = false;
  byId('btn-rec-stop').style.display = 'none';
  byId('rec-timer').textContent = '00:00';
}

function stopVideoRecord() {
  if (recorder?.state !== 'recording') return;
  byId('btn-rec-stop').disabled = true;
  byId('rec-dot').textContent = 'Saving…';
  recorder.stop();
}

function triggerUpload() {
  byId('file-input').click();
}

function handleFileSelect(input) {
  if (input.files[0]) preview(input.files[0], input.id === 'native-camera');
  input.value = '';
}

function clearSelectedMedia() {
  media = null;
  byId('snap-overlay').hidden = true;
  byId('snap-img').removeAttribute('src');
  const video = byId('snap-vid');
  video.pause();
  video.removeAttribute('src');
  video.load();
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = null;
  byId('cam-zone').classList.remove('active');
  byId('cam-prompt').style.visibility = '';
  byId('media-indicator').classList.remove('attached');
  byId('media-indicator').textContent = mediaHint;
  byId('report-error').hidden = true;
}

function retakeMedia() {
  const captured = byId('retake').dataset.captured === 'yes';
  clearSelectedMedia();
  if (captured) startCitizenCamera();
  else triggerUpload();
}

// Resize large phone images before upload. The server still validates and normalizes every photo.
async function preparePhoto(file) {
  const url = URL.createObjectURL(file);
  const image = new Image();
  image.src = url;
  try {
    await image.decode();
    const longest = Math.max(image.naturalWidth, image.naturalHeight);
    if (longest <= 2560 && file.size <= 15 * 1024 * 1024) return file;
    const scale = Math.min(1, 2560 / longest);
    const canvas = byId('cam-snapshot');
    canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
    canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
    canvas.getContext('2d').drawImage(image, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.9));
    if (blob?.size) return new File([blob], 'photo.jpg', { type: 'image/jpeg' });
  } catch {
    // HEIC and some other valid files need server-side decoding.
  } finally {
    URL.revokeObjectURL(url);
  }
  return file;
}

async function preview(file, captured = false) {
  if (checking || sending || recordTimer || media) return;
  const kind = fileKind(file);
  if (!kind || !file.size || file.size > 40 * 1024 * 1024) {
    showToast('Choose a supported photo or video up to 40 MB. Empty files cannot be sent.', 'error');
    return;
  }
  stopCitizenCamera();
  checking = true;
  byId('btn-report').disabled = true;
  byId('analyzing-overlay').hidden = false;
  byId('native-fallback').hidden = true;
  byId('report-error').hidden = true;
  try {
    if (kind === 'image') file = await preparePhoto(file);
    if (kind === 'image' && file.size > 15 * 1024 * 1024) {
      showToast('This photo is still over 15 MB. Try a smaller photo or use the camera.', 'error');
      return;
    }
    previewUrl = URL.createObjectURL(file);
    media = file;
    const target = byId(kind === 'image' ? 'snap-img' : 'snap-vid');
    byId('snap-img').hidden = kind !== 'image';
    byId('snap-vid').hidden = kind !== 'video';
    byId('snap-fallback').hidden = true;
    target.onerror = () => {
      if (previewUrl && target.src === previewUrl) {
        target.hidden = true;
        byId('snap-fallback').hidden = false;
      }
    };
    target.src = previewUrl;
    byId('cam-zone').classList.add('active');
    byId('cam-prompt').style.visibility = 'hidden';
    byId('snap-overlay').hidden = false;
    byId('retake').dataset.captured = captured ? 'yes' : 'no';
    byId('retake').textContent = captured ? 'Retake' : 'Replace';
    byId('media-indicator').classList.add('attached');
    byId('media-indicator').textContent = (kind === 'image' ? 'Photo' : 'Video') + ' attached. Ready to submit.';
  } catch {
    clearSelectedMedia();
    showToast('Could not prepare this attachment. Try another file or report without it.', 'error');
  } finally {
    checking = false;
    byId('btn-report').disabled = false;
    byId('analyzing-overlay').hidden = true;
  }
}
function setLocation(lat, lng, source) {
  if (!Number.isFinite(lat) || !Number.isFinite(lng) || Math.abs(lat) > 90 || Math.abs(lng) > 180) {
    showToast('Enter latitude from −90 to 90 and longitude from −180 to 180.', 'error');
    return;
  }
  gpsRequest++;
  byId('btn-detect').disabled = false;
  locationPin = { lat, lng };
  byId('loc-status').textContent = source;
  byId('loc-coords').textContent = `${lat.toFixed(5)}, ${lng.toFixed(5)}`;
  byId('manual-lat').value = lat.toFixed(6);
  byId('manual-lng').value = lng.toFixed(6);
  if (map && !marker) {
    marker = L.marker([lat, lng], { draggable: true }).addTo(map).bindTooltip('Incident location');
    marker.on('dragend', () => {
      const point = marker.getLatLng().wrap();
      setLocation(point.lat, point.lng, 'Pin moved');
    });
  }
  marker?.setLatLng([lat, lng]);
  if (source === 'GPS location' || source === 'Coordinates set') {
    map?.setView([lat, lng], 13);
  } else if (map && map.getZoom() < 11) {
    map.setView([lat, lng], 12);
  }
  if (!previewMode && !practice) fetchNearest();
}

function setManualLocation(event) {
  event.preventDefault();
  setLocation(byId('manual-lat').valueAsNumber, byId('manual-lng').valueAsNumber, 'Coordinates set');
  event.currentTarget.closest('details').open = false;
}

function toggleMap() {
  const expanded = byId('map-shell').classList.toggle('expanded');
  const button = byId('expand-map');
  button.setAttribute('aria-pressed', expanded);
  button.setAttribute('aria-label', expanded ? 'Close expanded map' : 'Expand map');
  button.querySelector('use').setAttribute('href', 'icons/ui.svg#' + (expanded ? 'close' : 'expand'));
  map?.invalidateSize();
}
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && byId('map-shell').classList.contains('expanded')) toggleMap();
});

function detectLocation() {
  if (!navigator.geolocation) {
    showToast('GPS is unavailable. Choose a map point or enter coordinates.', 'warning');
    return;
  }
  const request = ++gpsRequest;
  const previous = byId('loc-status').textContent;
  byId('btn-detect').disabled = true;
  byId('loc-status').textContent = 'Finding location…';
  navigator.geolocation.getCurrentPosition(
    ({ coords }) => {
      if (request === gpsRequest) setLocation(coords.latitude, coords.longitude, 'GPS location');
    },
    () => {
      if (request !== gpsRequest) return;
      byId('loc-status').textContent = previous;
      byId('btn-detect').disabled = false;
      showToast('GPS unavailable. Pin the incident or enter coordinates.', 'warning');
    },
    { timeout: 10000, maximumAge: 30000 },
  );
}

async function initMap() {
  if (!window.L) {
    byId('loc-status').textContent = 'Map unavailable. Use GPS or coordinates.';
    return;
  }
  map = L.map('citizen-map', { scrollWheelZoom: false }).setView([21, 79], 4);
  addTiles(map);
  map.on('click', ({ latlng }) => setLocation(latlng.lat, latlng.wrap().lng, 'Map pin set'));
  if (previewMode || practice) return;
  try {
    const offices = await api('/api/offices');
    directoryEmpty = offices.length === 0;
    if (directoryEmpty && !locationPin) showStationSetup();
    for (const office of offices) {
      const label = document.createElement('span');
      label.textContent = office.name;
      L.circleMarker([office.lat, office.lng], { radius: 6, color: '#fb682f' }).addTo(map).bindTooltip(label);
    }
  } catch {
    // Coordinates and GPS remain available if the station directory cannot load.
  }
}

function showStationSetup() {
  if (practice) return;
  directoryEmpty = true;
  const label = byId('nearest-pill-text');
  label.textContent = 'No approved station is available. In an emergency, call 112. ';
  const link = document.createElement('a');
  link.href = 'register.html';
  link.textContent = 'Register a station';
  label.append(link);
  const login = document.createElement('a');
  login.href = 'login.html';
  login.textContent = 'sign in to practise';
  label.append(' or ', login, '.');
  byId('nearest-pill').classList.add('show');
  document.querySelector('.fine-print span').textContent = 'No station available. Call 112 in an emergency.';
}

async function fetchNearest() {
  const { lat, lng } = locationPin;
  const request = ++nearestRequest;
  const label = byId('nearest-pill-text');
  byId('nearest-pill').classList.add('show');
  label.textContent = 'Looking for the nearest station…';
  if (nearestLine) {
    nearestLine.remove();
    nearestLine = null;
  }
  try {
    if (directoryEmpty) {
      const offices = await api('/api/offices');
      if (request !== nearestRequest) return;
      directoryEmpty = offices.length === 0;
      if (directoryEmpty) return showStationSetup();
    }
    const result = await api(`/api/offices/nearest?lat=${lat}&lng=${lng}`);
    if (request !== nearestRequest) return;
    directoryEmpty = false;
    document.querySelector('.fine-print span').textContent = 'Only the nearest approved station receives your report.';
    label.textContent = `${result.name} · ${result.distance_km} km straight-line distance`;
    if (map) nearestLine = L.polyline([[lat, lng], [result.lat, result.lng]], {
      color: '#ff682f', dashArray: '6,6', interactive: false,
    }).addTo(map);
  } catch (error) {
    if (request !== nearestRequest) return;
    if (error.status === 404) {
      directoryEmpty = true;
      showStationSetup();
    } else label.textContent = 'Station lookup is temporarily unavailable.';
  }
}

function requestId() {
  if (crypto.randomUUID) return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('');
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-');
}

async function submitReport() {
  if (sending || checking) return;
  if (stream || recordTimer) {
    showToast('Finish recording or close the camera first.', 'warning');
    byId('cam-zone').scrollIntoView({ block: 'center' });
    return;
  }
  if (byId('btn-detect').disabled) {
    showToast('Wait for GPS or set the location manually.', 'warning');
    return;
  }
  const coords = document.querySelector('.manual-location');
  const lat = byId('manual-lat');
  const lng = byId('manual-lng');
  if (lat.value !== (locationPin?.lat.toFixed(6) ?? '') || lng.value !== (locationPin?.lng.toFixed(6) ?? '')) {
    coords.open = true;
    if (!coords.querySelector('form').reportValidity()) return;
    setLocation(lat.valueAsNumber, lng.valueAsNumber, 'Coordinates set');
    coords.open = false;
  }
  if (!locationPin) {
    showToast('Choose the incident location by GPS, map pin, or coordinates.', 'error');
    byId('report-sheet').scrollIntoView({ behavior: 'smooth' });
    return;
  }
  const button = byId('btn-report');
  byId('report-error').hidden = true;
  stopCitizenCamera();
  sending = true;
  byId('report-sheet').inert = true;
  button.disabled = true;
  button.querySelector('span').textContent = 'Submitting report…';
  const body = new FormData();
  body.append('lat', locationPin.lat);
  body.append('lng', locationPin.lng);
  body.append('address', byId('addr-hint').value.trim());
  body.append('citizen_name', byId('citizen-name').value.trim());
  body.append('citizen_phone', byId('citizen-phone').value.trim());
  const signature = JSON.stringify([...body]);
  if (!lastSubmission || signature !== lastSubmission.signature || media !== lastSubmission.media) {
    submissionId = requestId();
    lastSubmission = { signature, media };
  }
  body.append('client_request_id', submissionId);
  if (media) body.append(fileKind(media), media);
  try {
    if (directoryEmpty) {
      const offices = await api('/api/offices');
      if (!offices.length) {
        showStationSetup();
        byId('nearest-pill').scrollIntoView({ block: 'center' });
        showToast('No station is available. In an emergency, call 112.', 'warning');
        return;
      }
      directoryEmpty = false;
    }
    const result = await api(practice ? '/api/practice-reports' : '/api/reports', { method: 'POST', body });
    byId('suc-station').textContent = result.office_name;
    byId('suc-dist').textContent = `Report reference: ${result.report_id}`;
    byId('success-screen').showModal();
  } catch (error) {
    const hint = media && [413, 422, 503].includes(error.status)
      ? ' Remove the attachment to send just the location and details.' : '';
    const box = byId('report-error');
    box.textContent = `${error.message}${hint} In an emergency, call 112.`;
    box.hidden = false;
    if (error.status === 404) showStationSetup();
  } finally {
    sending = false;
    byId('report-sheet').inert = false;
    button.disabled = false;
    button.querySelector('span').textContent = submitLabel;
  }
}

function reportAnother() {
  byId('success-screen').close();
}
byId('success-screen').addEventListener('close', () => {
  submissionId = null;
  lastSubmission = null;
  clearSelectedMedia();
  for (const id of ['citizen-name', 'citizen-phone', 'addr-hint', 'manual-lat', 'manual-lng']) byId(id).value = '';
  locationPin = null;
  nearestRequest++;
  gpsRequest++;
  marker?.remove();
  nearestLine?.remove();
  marker = nearestLine = null;
  byId('loc-status').textContent = pinHint();
  byId('loc-coords').textContent = '';
  byId('nearest-pill').classList.remove('show');
  document.querySelector('.manual-location').open = false;
  map?.setView([21, 79], 4);
  byId('btn-detect').focus();
  window.scrollTo(0, 0);
});

window.addEventListener('pagehide', stopCitizenCamera);
window.addEventListener('DOMContentLoaded', () => {
  if (practice) {
    document.querySelector('.hero h1').textContent = 'Practice report';
    byId('practice-notice').hidden = false;
    byId('practice-label').textContent = 'Private practice. Use sample data only.';
    byId('suc-practice').hidden = false;
    byId('success-title').textContent = 'Practice report submitted';
    byId('btn-report').querySelector('span').textContent = submitLabel;
    document.querySelector('.fine-print span').textContent = 'Only your practice station will receive this report.';
    api('/api/auth/me').then(station => {
      if (!station.practice_only) return location.replace('/dashboard');
      byId('practice-label').textContent = 'Private practice with ' + station.name + '. Use sample data only.';
    }).catch(error => {
      if (error.status === 401) location.replace('/login');
      else showToast(error.message, 'error');
    });
  }
  byId('loc-status').textContent = pinHint();
  initMap();
  const zone = byId('cam-zone');
  if (zone) {
    zone.addEventListener('dragover', event => {
      event.preventDefault();
      zone.classList.add('drag-over');
    });
    zone.addEventListener('dragleave', () => zone.classList.remove('drag-over'));
    zone.addEventListener('drop', event => {
      event.preventDefault();
      zone.classList.remove('drag-over');
      const file = event.dataTransfer?.files?.[0];
      if (file) preview(file);
    });
  }
});

bindActions('click', {
  openGuide: () => byId('guide').showModal(), toggleMap, stopCitizenCamera,
  flipCamera, retakeMedia, nativePhoto, startCitizenCamera, triggerUpload, captureFrame,
  startVideoRecord, stopVideoRecord, clearSelectedMedia, detectLocation, submitReport, reportAnother,
});
bindActions('change', { handleFileSelect: event => handleFileSelect(event.currentTarget) });
bindActions('submit', { setManualLocation });
