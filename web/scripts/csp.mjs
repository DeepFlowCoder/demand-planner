// GitHub Pages cannot set response headers, so the policy travels in a <meta http-equiv> tag the build writes.
// The origins below are the only ones Firebase's anonymous sign-in and Firestore reach; the browser-only build gets none.
const FIREBASE_ORIGINS = [
  "https://identitytoolkit.googleapis.com",
  "https://securetoken.googleapis.com",
  "https://firestore.googleapis.com",
];

export function policy(config) {
  const connect = ["'self'"];
  if (config.mode === "firebase") {
    if (config.emulator) {
      connect.push(config.emulator.auth, `http://${config.emulator.firestoreHost}:${config.emulator.firestorePort}`);
    } else {
      connect.push(...FIREBASE_ORIGINS);
    }
  }
  return [
    "default-src 'self'",
    "worker-src 'self'",
    `connect-src ${connect.join(" ")}`,
    "img-src 'self' data: blob:",
    "style-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
  ].join("; ");
}

// frame-ancestors and sandbox are ignored in a meta tag, so they are left out.
export function securityTags(config) {
  return `<meta http-equiv="Content-Security-Policy" content="${policy(config)}">\n  <meta name="referrer" content="no-referrer">`;
}
