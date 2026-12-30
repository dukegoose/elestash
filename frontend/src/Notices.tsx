import { useState, useSyncExternalStore, type ReactNode } from "react";
import { activateUpdate, dismissUpdate, getSnapshot, subscribe } from "./pwa";
import { hasUnsaved } from "./unsaved";

const Strip = ({ warn, children }: { warn?: boolean; children: ReactNode }) => (
  <div role="status" className={`shrink-0 border-b border-line ${warn ? "warn-strip" : "bg-card"}`}>
    <div className="mx-auto flex max-w-3xl flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2.5 lg:px-6">{children}</div>
  </div>
);
const Text = ({ title, children, warn }: { title: string; children: ReactNode; warn?: boolean }) => (
  <div className="min-w-[200px] flex-1"><div className="text-[15px] font-semibold leading-snug">{title}</div>
    <div className={`mt-0.5 text-[13.5px] leading-snug ${warn ? "" : "text-mute"}`}>{children}</div></div>
);
const Acts = ({ children }: { children: ReactNode }) => <div className="flex basis-full justify-end gap-2 sm:basis-auto">{children}</div>;

/** Full-width strip under the app header: gateway expiry first, then "new version ready" (with an unsaved-changes warning before Reload). */
export function Notices() {
  const s = useSyncExternalStore(subscribe, getSnapshot);
  const [warn, setWarn] = useState(false);
  if (s.gateway) return (
    <Strip warn><Text warn title="Your gateway sign-in has expired">Sign in again to reconnect to Elestash. Captures waiting to send stay on this device.</Text>
      <Acts><button className="btn btn-primary" onClick={() => location.assign("/")}>Sign in again</button></Acts></Strip>
  );
  if (!s.updateReady || s.dismissed) return null;
  if (warn) return (
    <Strip><div className="min-w-[200px] flex-1 basis-full"><div className="text-[15px] font-semibold leading-snug">A new version of Elestash is ready</div>
      <div className="mt-0.5 text-[13.5px] leading-snug text-mute">Reload to use it. Nothing reloads until you choose.</div>
      <div className="warn-box mt-2.5 px-2.5 py-2 text-[13px] leading-snug"><b className="font-semibold">Unsaved changes.</b> Reloading now will discard them. Captures waiting to send stay on this device.</div></div>
      <div className="flex basis-full justify-end gap-2"><button className="btn" onClick={() => setWarn(false)}>Keep editing</button><button className="btn btn-primary" onClick={activateUpdate}>Reload anyway</button></div></Strip>
  );
  return (
    <Strip><Text title="A new version of Elestash is ready">Reload to use it. Nothing reloads until you choose.</Text>
      <Acts><button className="btn !bg-transparent text-mute" onClick={dismissUpdate}>Later</button>
        <button className="btn btn-primary" onClick={() => (hasUnsaved() ? setWarn(true) : activateUpdate())}>Reload</button></Acts></Strip>
  );
}
