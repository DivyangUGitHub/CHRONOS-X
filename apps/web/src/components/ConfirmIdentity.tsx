import { useEffect, useRef, useState } from "react";
import { post, setIdentityPrompt } from "../api/client";

/** Asks for the password again when the server wants a recent proof of identity, then retries. */
export function ConfirmIdentity() {
  const dialog = useRef<HTMLDialogElement>(null);
  const answer = useRef<(ok: boolean) => void>(() => {});
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    setIdentityPrompt(
      () =>
        new Promise((resolve) => {
          answer.current = resolve;
          setPassword("");
          setError("");
          dialog.current?.showModal();
        }),
    );
    return () => setIdentityPrompt(null);
  }, []);

  const submit = async () => {
    try {
      await post("/sessions/confirm", { password });
      answer.current(true);
      dialog.current?.close();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <dialog
      ref={dialog}
      className="dialog"
      aria-labelledby="confirm-h"
      onClose={() => answer.current(false)} // no effect once answered: a promise settles once
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <h2 id="confirm-h">Confirm it is you</h2>
        <p>Exports, approvals and access changes need a recent sign-in.</p>
        <label className="field">
          Password
          <input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        {error && (
          <p className="callout bad" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <button type="button" className="btn" onClick={() => dialog.current?.close()}>
            Cancel
          </button>
          <button className="btn primary">Continue</button>
        </div>
      </form>
    </dialog>
  );
}
