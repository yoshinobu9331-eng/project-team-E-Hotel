// Small helpers shared by the placeholder pages.
import { ApiError, forgetCsrfToken, post } from "./api.js";

/** A person-friendly sentence for any error, including per-field validation messages. */
export function describeError(error) {
  if (!(error instanceof ApiError)) return "Something went wrong. Please try again.";
  const fields = Object.entries(error.fieldErrors);
  let text = error.message;
  if (fields.length > 0) {
    text += " " + fields.map(([field, message]) => `${field}: ${message}`).join("; ");
  }
  if (error.requestId) text += ` (ref ${error.requestId})`;
  return text;
}

export function showMessage(node, text, { error = false } = {}) {
  node.textContent = text;
  node.classList.toggle("error", error);
  node.hidden = !text;
}

export function wireLogout(button) {
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await post("/api/v1/auth/logout");
    } catch {
      /* the session may already be over; go to the login page either way */
    }
    forgetCsrfToken();
    globalThis.location.assign("/login");
  });
}

/** Run an action from a click, showing the result or the error in `messageNode`. */
export async function runAction(messageNode, action, successText) {
  try {
    const result = await action();
    showMessage(messageNode, successText || "Done.");
    return result;
  } catch (error) {
    showMessage(messageNode, describeError(error), { error: true });
    return null;
  }
}
