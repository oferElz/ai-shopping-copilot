/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** "true" when started with `npm run dev:mock`: MSW answers every /api call. */
  readonly VITE_USE_MSW?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
