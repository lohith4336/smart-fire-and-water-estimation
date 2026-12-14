async function handleLogin(event) {
  event.preventDefault();
  const button = byId('login-btn');
  const errorBox = byId('login-error');
  const label = button.textContent;
  button.disabled = true;
  button.textContent = 'Signing in…';
  errorBox.classList.add('hidden');
  try {
    await api('/api/auth/login', {
      method: 'POST', json: { name: byId('login-name').value.trim(), password: byId('login-pass').value },
    });
    location.assign('/dashboard');
  } catch (error) {
    errorBox.textContent = error.message;
    errorBox.classList.remove('hidden');
    button.disabled = false;
    button.textContent = label;
  }
}

let stationMarker = null;

function initStationMap() {
  if (!byId('reg-map')) return;
  const map = window.L && L.map('reg-map', { scrollWheelZoom: false }).setView([21, 79], 4);
  if (map) addTiles(map);
  const lat = byId('reg-lat');
  const lng = byId('reg-lng');
  const detect = byId('reg-detect');
  const status = byId('reg-location-status');
  let lookup = 0;
  function cancelLookup() {
    lookup++;
    detect.disabled = false;
    status.textContent = 'Check the station pin before registering.';
  }
  function syncMarker() {
    cancelLookup();
    if (!map) return;
    if (!lat.validity.valid || !lng.validity.valid) {
      stationMarker?.remove();
      stationMarker = null;
      return;
    }
    const point = [lat.valueAsNumber, lng.valueAsNumber];
    if (!stationMarker) {
      stationMarker = L.marker(point, { draggable: true }).addTo(map);
      stationMarker.on('dragend', () => setPoint(stationMarker.getLatLng().wrap()));
    }
    stationMarker.setLatLng(point);
    map.setView(point, Math.max(12, map.getZoom()));
  }
  function setPoint(point) {
    lat.value = point.lat.toFixed(6);
    lng.value = point.lng.toFixed(6);
    syncMarker();
  }
  map?.on('click', ({ latlng }) => setPoint(latlng.wrap()));
  for (const input of [lat, lng]) {
    input.addEventListener('input', cancelLookup);
    input.addEventListener('change', syncMarker);
  }
  detect.addEventListener('click', () => {
    const request = ++lookup;
    function failed() {
      if (request !== lookup) return;
      detect.disabled = false;
      status.textContent = 'GPS unavailable. Allow location access or choose the station pin manually.';
    }
    if (!navigator.geolocation) return failed();
    detect.disabled = true;
    status.textContent = 'Finding your location…';
    navigator.geolocation.getCurrentPosition(({ coords }) => {
      if (request !== lookup) return;
      setPoint({ lat: coords.latitude, lng: coords.longitude });
      map?.setView([coords.latitude, coords.longitude], 17);
      const accuracy = coords.accuracy > 0 ? 'GPS accuracy ±' + Math.ceil(coords.accuracy) + ' m.' : 'Location detected.';
      status.textContent = accuracy + ' Adjust the pin if needed.';
    }, failed, { enableHighAccuracy: true, timeout: 15000, maximumAge: 10000 });
  });
}

async function handleRegister(event) {
  event.preventDefault();
  const button = byId('reg-btn');
  const errorBox = byId('reg-error');
  const success = byId('reg-success');
  const label = button.textContent;
  errorBox.classList.add('hidden');
  success.classList.add('hidden');
  const password = byId('reg-pass').value;
  if (byId('reg-detect').disabled) {
    showToast('Wait for GPS or set the location manually.', 'warning');
    return;
  }
  if (password !== byId('reg-pass2').value) {
    errorBox.textContent = 'The passwords do not match.';
    errorBox.classList.remove('hidden');
    return;
  }
  button.disabled = true;
  button.textContent = 'Registering…';
  try {
    const result = await api('/api/auth/register', {
      method: 'POST',
      json: {
        name: byId('reg-name').value.trim(), address: byId('reg-address').value.trim(),
        contact: byId('reg-contact').value.trim(), password,
        lat: byId('reg-lat').valueAsNumber, lng: byId('reg-lng').valueAsNumber,
      },
    });
    event.target.reset();
    stationMarker?.remove();
    stationMarker = null;
    if (result.practice_only) {
      success.firstChild.textContent = 'Practice station ready. Sign in to send a private test report. Public reports require approval. ';
    }
    success.classList.remove('hidden');
    event.target.hidden = true;
    success.querySelector('a').focus();
  } catch (error) {
    errorBox.textContent = error.message;
    errorBox.classList.remove('hidden');
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

window.addEventListener('DOMContentLoaded', initStationMap);

bindActions('submit', { handleLogin, handleRegister });
