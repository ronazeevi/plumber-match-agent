"use strict";

const $ = (id) => document.getElementById(id);
const log = $("log");
let chatId = null;

// כל טקסט נכנס דרך textContent, ולכן הודעה לא יכולה להריץ קוד בעמוד.
function add(tag, className, text, parent = log) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  parent.append(node);
  return node;
}

const scroll = () => { log.scrollTop = log.scrollHeight; };

function greet() {
  add("div", "bubble agent", "שלום. אפשר לספר במילים פשוטות מה קרה ואיפה בבית, ונמשיך משם יחד.");
}

const shekels = (n) => `${n.toLocaleString("he-IL")} ש"ח`;

function showTrack(title, cost, plumbers) {
  if (!plumbers.length) return;
  const section = add("section", "track");
  add("h2", "", title, section);
  add("p", "hint", cost, section);
  const cards = add("div", "cards", "", section);
  for (const p of plumbers) {
    const card = add("article", "card", "", cards);
    add("h3", "", p.name, card);
    add("p", "when" + (p.free === "עכשיו" ? " now" : ""), `זמינות: ${p.free}`, card);
    if (p.full_price_ils) add("p", "", `מחיר מלא לביקור: ${shekels(p.full_price_ils)}`, card);
    if (p.customer_pays_ils) add("p", "when", `החלק שלך לפי הפוליסה: ${shekels(p.customer_pays_ils)}`, card);
    add("p", "", p.skills, card);
    add("p", "hint", `דירוג ${p.rating} מתוך 5, ${p.raters} מדרגים`, card);
  }
}

function showPlumbers({ arrangement, partial, private: own }) {
  if (arrangement) {
    const cost = arrangement.copay_ils === null
      ? "ההשתתפות שלך לביקור לא רשומה אצלנו. נציג יבדוק."
      : `ההשתתפות שלך: ${shekels(arrangement.copay_ils)} לביקור.`;
    showTrack("שרברב בהסדר", cost, arrangement.plumbers);
  }
  if (partial) {
    const share = partial.share_clause ? `כתוב בפוליסה: "${partial.share_clause}".` : "החלק של החברה לא רשום אצלנו. נציג יבדוק.";
    showTrack("שרברב מחוץ להסדר, החברה משלמת חלק", share, partial.plumbers);
  }
  if (own) {
    const refund = own.refund_clause ? `כתוב בפוליסה: "${own.refund_clause}".` : "סכום ההחזר לא רשום אצלנו. נציג יבדוק.";
    showTrack("שרברב פרטי", `משלמים את המחיר המלא ומגישים חשבונית. ${refund}`, own.plumbers);
  }
}

// מחזיר פונקציה שמקבלת אירועים ומציגה אותם לפי הסדר.
function painter() {
  let bubble = null;
  return (event) => {
    if (event.type === "text") {
      bubble ??= add("div", "bubble agent");
      bubble.textContent += event.text;
      return;
    }
    bubble = null;
    if (event.type === "customer") {
      const mine = add("div", "bubble customer", event.text);
      if (event.photos) add("div", "hint", event.photos === 1 ? "צורפה תמונה אחת" : `צורפו ${event.photos} תמונות`, mine);
    }
    if (event.type === "safety") {
      const box = add("div", "safety");
      add("strong", "", "קודם כול, בטיחות", box);
      add("span", "", event.text, box);
    }
    if (event.type === "plumbers") showPlumbers(event);
    if (event.type === "case") add("p", "note", `נפתחה פנייה מספר ${event.case_number}. נציג יחזור אליך לאישור.`);
    if (event.type === "error") add("p", "note problem", event.text);
  };
}

async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("אין חיבור לשרת. כדאי לבדוק את האינטרנט ולנסות שוב.");
  }
  if (response.ok) return response;
  const body = await response.json().catch(() => ({}));
  const error = new Error(typeof body.detail === "string" ? body.detail : "הבקשה לא התקבלה. אפשר לנסות שוב.");
  error.status = response.status;
  throw error;
}

const json = (body) => ({ method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

function showSignIn() {
  $("chat").hidden = $("new-chat").hidden = true;
  $("sign-in").hidden = false;
  $("code").focus();
}

function showChat() {
  $("sign-in").hidden = true;
  $("chat").hidden = $("new-chat").hidden = false;
  $("text").focus();
}

let chosen = [];

function setPhotos(photos) {
  chosen = photos;
  $("chosen").hidden = !photos.length;
  $("chosen-text").textContent = photos.length === 1 ? "תמונה אחת מוכנה לשליחה" : `${photos.length} תמונות מוכנות לשליחה`;
}

// הקטנה ל-JPEG: פחות עלות, ופרטים כמו מיקום הצילום לא נשלחים.
async function shrink(file) {
  const image = await createImageBitmap(file);
  const scale = Math.min(1, 1568 / Math.max(image.width, image.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(image.width * scale));
  canvas.height = Math.max(1, Math.round(image.height * scale));
  canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
  for (const quality of [0.85, 0.6, 0.4]) {
    const blob = await new Promise((done) => canvas.toBlob(done, "image/jpeg", quality));
    if (blob && blob.size <= 1024 * 1024) return blob;
  }
  throw new Error("too large");
}

function setBusy(busy) {
  $("photos").disabled = $("send").disabled = $("policy").disabled = $("new-chat").disabled = busy;
}

async function newChat() {
  chatId = (await (await api("/api/chats", { method: "POST" })).json()).id;
  localStorage.setItem("chat", chatId);
  log.replaceChildren();
  setPhotos([]);
  greet();
  showChat();
}

async function send(text, photos) {
  const paint = painter();
  paint({ type: "customer", text, photos: photos.length });
  const waiting = add("p", "note waiting", "קוראים את ההודעה…");
  scroll();
  let finished = false;
  let answered = false;
  try {
    const body = new FormData();
    body.append("text", text);
    for (const photo of photos) body.append("photos", photo, "photo.jpg");
    const response = await api(`/api/chats/${chatId}/messages`, { method: "POST", body });
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let rest = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      const lines = (rest + value).split("\n");
      rest = lines.pop();
      for (const line of lines) {
        const event = JSON.parse(line);
        if (event.type === "done" || event.type === "error") finished = true;
        if (event.type === "done") answered = true;
        if (event.type === "text") waiting.remove();
        paint(event);
        if (waiting.isConnected) log.append(waiting);
        scroll();
      }
    }
    if (!finished) throw new Error("החיבור נקטע באמצע. אפשר לשלוח שוב.");
  } catch (error) {
    if (error.status === 401) return showSignIn();
    paint({ type: "error", text: error.status || !(error instanceof TypeError) ? error.message : "החיבור נקטע באמצע. אפשר לשלוח שוב." });
  } finally {
    if (!answered) {
      // ההודעה לא נשמרה, ולכן היא חוזרת לתיבה ואפשר לשלוח שוב.
      $("text").value ||= text;
      if (!chosen.length) setPhotos(photos);
    }
    waiting.remove();
    scroll();
  }
}

$("sign-in").addEventListener("submit", async (event) => {
  event.preventDefault();
  const problem = event.target.querySelector(".problem");
  problem.textContent = "";
  try {
    await api("/api/session", json({ code: $("code").value }));
    await newChat();
  } catch (error) {
    problem.textContent = error.message;
  }
});

$("composer").addEventListener("submit", async (event) => {
  event.preventDefault();
  const photos = chosen;
  const text = $("text").value.trim() || (photos.length ? "צירפתי תמונה." : "");
  if (!text || $("send").disabled) return;
  $("text").value = "";
  setPhotos([]);
  setBusy(true);
  await send(text, photos);
  setBusy(false);
  $("text").focus();
});

$("text").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("composer").requestSubmit();
  }
});

$("photos").addEventListener("change", async () => {
  const files = [...$("photos").files];
  $("photos").value = "";
  setBusy(true);
  try {
    if (chosen.length + files.length > 3) throw new Error("אפשר לצרף עד 3 תמונות להודעה.");
    const small = await Promise.all(files.map((file) => shrink(file).catch(() => {
      throw new Error("לא הצלחנו לפתוח את התמונה. כדאי לנסות JPG או PNG.");
    })));
    setPhotos([...chosen, ...small]);
  } catch (error) {
    add("p", "note problem", error.message);
    scroll();
  }
  setBusy(false);
});

$("drop-photos").addEventListener("click", () => setPhotos([]));

$("policy").addEventListener("change", async () => {
  const file = $("policy").files[0];
  if (!file) return;
  setBusy(true);
  const note = add("p", "note", "קוראים את הפוליסה…");
  scroll();
  try {
    const body = new FormData();
    body.append("file", file);
    const terms = await (await api(`/api/chats/${chatId}/policy`, { method: "POST", body })).json();
    const headline = {
      arrangement: "לפי הפוליסה, השרברב הוא שרברב בהסדר.",
      private: "לפי הפוליסה, בוחרים שרברב פרטי, משלמים ומגישים חשבונית.",
      choice: "לפי הפוליסה, אפשר לבחור בין שרברב בהסדר לשרברב פרטי.",
      depends: "בפוליסה יש יותר ממסלול אחד, ולא ברור מהקובץ איזה מהם שלך.",
      not_stated: "לא מצאנו בקובץ מי יכול לבצע את התיקון.",
    }[terms.track];
    const page = terms.page ? ` (עמוד ${terms.page})` : "";
    note.textContent = headline + (terms.quote ? ` כתוב שם: "${terms.quote}"${page}` : "")
      + (terms.copay_ils === null ? "" : ` השתתפות בביקור של שרברב בהסדר: ${shekels(terms.copay_ils)}.`)
      + (terms.partial ? ` החברה מציעה גם שרברב מחוץ להסדר. ${terms.partial.clause ? `כתוב: "${terms.partial.clause}"` : "החלק שהיא משלמת לא כתוב."}` : "")
      + (terms.refund ? ` על החזר כתוב: "${terms.refund}"` : "");
  } catch (error) {
    note.textContent = error.message;
    note.classList.add("problem");
  } finally {
    $("policy").value = "";
    setBusy(false);
    scroll();
  }
});

$("new-chat").addEventListener("click", () => newChat().catch(showSignIn));

(async () => {
  chatId = localStorage.getItem("chat");
  if (!chatId) return showSignIn();
  try {
    const { events } = await (await api(`/api/chats/${encodeURIComponent(chatId)}`)).json();
    greet();
    events.forEach(painter());
    showChat();
    scroll();
  } catch {
    showSignIn();
  }
})();
