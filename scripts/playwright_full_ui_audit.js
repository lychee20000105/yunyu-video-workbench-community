const { runAudit } = require("./playwright_check");

const sizes = [
  { width: 390, height: 844 },
  { width: 768, height: 1024 },
  { width: 1024, height: 680 },
  { width: 1280, height: 720 },
  { width: 1366, height: 768 },
  { width: 1440, height: 900 },
  { width: 1920, height: 1080 },
  { width: 1024, height: 576 },
  { width: 853, height: 480 },
  { width: 640, height: 360 },
];

runAudit(sizes)
  .then((result) => console.log(JSON.stringify({ ok: true, viewports: Object.keys(result) }, null, 2)))
  .catch((error) => { console.error(error); process.exit(1); });
