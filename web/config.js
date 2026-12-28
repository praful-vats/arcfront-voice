// Deployment settings for the browser demo. Edit after deploying the token server.
// tokenServer: the public HTTPS URL of the backend that issues LiveKit tokens (no trailing slash).
// Leave empty to use the manual-token section on the page instead.
// On localhost, talk to the local token server (scripts/run_local_demo.sh).
const onLocal = ["localhost", "127.0.0.1"].includes(location.hostname);
window.ARCFRONT = {
  tokenServer: onLocal ? "http://localhost:8000" : "https://16-178-60-152.sslip.io",
  practiceName: "Bayview Dental (synthetic)",
};
