// Start reading the editor snapshot while the browser loads the tool panels.
// Only index.html imports this module. Further loads always request fresh data.
import {api} from "./ws.js";

let first = api("project");
first.catch(() => {}); // load() displays the original rejection, even on a slow module graph.

export function requestProject() {
  const request = first;
  first = null;
  return request ?? api("project");
}
