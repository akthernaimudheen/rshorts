// Entry point.
//
// PHASE 2: the beta console is the application. The upstream App.jsx /
// Landing.jsx / Legal.jsx tree is intentionally left in the repository but no
// longer mounted - it carries upstream branding, marketing copy, pricing and
// routes for features the beta gate closes (social publishing, public
// galleries, AI spokesperson, URL ingestion). Rebranding and rebuilding that
// surface is a later phase; the safe interim state is not to serve it.

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import BetaApp from "./beta/BetaApp.jsx";
import { MotionConfig } from "motion/react";
import { AppBoundary } from "./beta/AppBoundary.jsx";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    {/* A render error used to blank the page entirely: no message,
        no navigation, and nothing in the network log to explain it. */}
    <AppBoundary>
      <MotionConfig reducedMotion="user">
        <BetaApp />
      </MotionConfig>
    </AppBoundary>
  </StrictMode>,
);
