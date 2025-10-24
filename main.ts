import app from "./src/app";

export default {
  port: 8000,
  fetch: app.fetch,
  idleTimeout: 100,
};
