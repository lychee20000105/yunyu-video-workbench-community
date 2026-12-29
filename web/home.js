// Older desktop clients open the server root after login. Keep them entering
// the authenticated workspace while browsers see the public product homepage.
if (/\bElectron\//.test(navigator.userAgent)) {
  window.location.replace("/app");
}
