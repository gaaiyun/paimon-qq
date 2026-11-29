import React from "react";
import ReactDOM from "react-dom/client";
import { MantineProvider, createTheme, useMantineColorScheme } from "@mantine/core";
import { useEffect } from "react";
import "@mantine/core/styles.css";
import App from "./App";
import "./App.css";
import { isTauriRuntime } from "./platform/runtime";
import { useSettingsStore } from "./stores/settingsStore";

const tauriRuntime = isTauriRuntime();
document.documentElement.dataset.runtime = tauriRuntime ? "tauri" : "web";

/** Shared celestial palette for chat and settings. */
const theme = createTheme({
  primaryColor: "celestial",
  defaultRadius: "lg",
  colors: {
    celestial: [
      "#eefaff",
      "#d9f3fc",
      "#b6e5f5",
      "#8dd5ee",
      "#74c7e9",
      "#54add3",
      "#3f8eaf",
      "#34738e",
      "#2d6075",
      "#234c5e",
    ],
    dark: [
      "#f6f8ff",
      "#dce7f5",
      "#b8c8dc",
      "#8595ad",
      "#506079",
      "#34445f",
      "#273650",
      "#1e2b43",
      "#18233d",
      "#10182b",
    ],
  },
});

function ColorSchemeSync() {
  const preference = useSettingsStore((state) => state.settings.general.theme);
  const { setColorScheme } = useMantineColorScheme();
  useEffect(() => {
    setColorScheme(preference === "system" ? "auto" : preference);
  }, [preference, setColorScheme]);
  return null;
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <MantineProvider theme={theme} defaultColorScheme="dark">
      <ColorSchemeSync />
      <App />
    </MantineProvider>
  </React.StrictMode>,
);

if ("serviceWorker" in navigator && import.meta.env.PROD && !tauriRuntime) {
  window.addEventListener("load", () => {
    void navigator.serviceWorker.register("/sw.js");
  });
}
