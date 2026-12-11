const byId = (id) => document.getElementById(id);
const state = { user: null, pending: false, disposeParent: null };
const conversation = byId("conversation");
const account = byId("account-panel");
const greeting = "Hi! What are you in the mood for? You can ask for a book or a video.";

async function api(path, method = "GET", data) {
  const options = { method };
  if (data !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(data);
  }
  const response = await fetch("/api" + path, options);
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "The request failed.");
  return payload;
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function notice(message) {
  byId("notice").textContent = message;
}

function run(task) {
  return async (event) => {
    if (event) event.preventDefault();
    const control = event?.submitter || event?.currentTarget;
    if (control instanceof HTMLButtonElement) control.disabled = true;
    try {
      await task(event);
    } catch (error) {
      notice(error.message);
    } finally {
      if (control instanceof HTMLButtonElement) control.disabled = false;
    }
  };
}

function button(label, task) {
  const control = element("button", label);
  control.type = "button";
  control.addEventListener("click", run(task));
  return control;
}

function actions(...controls) {
  const row = element("div", undefined, "actions");
  row.append(...controls);
  return row;
}

function field(name, label, options = {}) {
  const wrapper = element("label", label);
  let input;
  if (options.choices) {
    input = element("select");
    for (const choice of options.choices) {
      const [value, text] = Array.isArray(choice) ? choice : [choice, choice];
      const option = element("option", text);
      option.value = value;
      input.append(option);
    }
  } else {
    input = element("input");
    input.type = options.type || "text";
    if (options.type === "number") {
      input.min = options.min ?? 6;
      input.max = options.max ?? 12;
    }
    if (options.type === "password") input.autocomplete = options.autocomplete || "current-password";
  }
  input.name = name;
  input.required = options.required ?? true;
  if (options.value !== undefined && options.value !== null) input.value = options.value;
  wrapper.append(input);
  return wrapper;
}

function form(label, inputs, submit) {
  const control = element("form", undefined, "form");
  const submitButton = element("button", label, "primary");
  submitButton.type = "submit";
  control.append(...inputs, submitButton);
  control.addEventListener("submit", run(() => submit(Object.fromEntries(new FormData(control)), control)));
  return control;
}

function section(title, ...nodes) {
  const content = element("section", undefined, "panel");
  content.append(element("h2", title), ...nodes);
  return content;
}

function displayList(host, items, message, display) {
  const list = element("ul");
  for (const item of items) {
    const row = element("li");
    row.append(display(item));
    list.append(row);
  }
  host.replaceChildren(items.length ? list : element("p", message));
}

function addMessage(text, user = false) {
  conversation.append(element("p", text, user ? "bubble user" : "bubble"));
  conversation.scrollTop = conversation.scrollHeight;
}

function useArtworkFallback(image) {
  const fallback = image.dataset.artFallback;
  function replaceArtwork() {
    if (image.getAttribute("src") !== fallback) image.src = fallback;
  }
  image.addEventListener("error", replaceArtwork);
  if (image.complete && !image.naturalWidth) replaceArtwork();
}

function cards(items, age, favouriteBase, browseFilters = null) {
  const grid = element("div", undefined, "cards");
  for (const item of items) {
    const card = element("article", undefined, "card");
    const details = item.kind === "book" ? "Book" : "Video";
    const title = element("h3");
    const detailsLink = element("a", item.title);
    const query = browseFilters || new URLSearchParams({ age });
    detailsLink.href = "/details/" + encodeURIComponent(item.id) + "?" + query;
    title.append(detailsLink);
    const cover = element("a", undefined, "media-placeholder");
    cover.href = detailsLink.href;
    cover.tabIndex = -1;
    cover.setAttribute("aria-hidden", "true");
    cover.classList.add(item.kind + "-art");
    const artwork = element("img");
    artwork.alt = "";
    if (browseFilters) artwork.loading = "lazy";
    artwork.dataset.artFallback = item.display.fallback;
    artwork.src = item.display.artwork;
    useArtworkFallback(artwork);
    cover.append(artwork);
    const labels = element("div", undefined, "card-badges");
    labels.append(element("span", details, "badge"));
    const genre = item.metadata?.genre || item.topics[0];
    if (genre) {
      labels.append(element("span", genre[0].toUpperCase() + genre.slice(1), "badge genre-badge"));
    }
    card.append(
      cover,
      labels,
      title,
      element("p", "Ages " + item.min_age + "–" + item.max_age, "meta"),
    );
    if (!browseFilters) card.append(element("p", item.description));
    if (item.matched_topics?.length) {
      card.append(element("p", "Matches " + item.matched_topics.join(", "), "meta"));
    }
    if (item.url) {
      const link = element("a", "Open source ↗");
      link.href = item.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      card.append(link);
    } else {
      card.append(element("p", "Fictional sample", "meta"));
    }
    const controls = [];
    const favourites = favouriteBase ?? (state.user?.role === "child" ? "/favourites" : null);
    if (favourites) controls.push(button("Save", async () => {
      await api(favourites + "/" + encodeURIComponent(item.id), "PUT", {});
      notice("Saved to favourites.");
    }));
    if (["child", "parent"].includes(state.user?.role)) {
      controls.push(form("Rate", [
        field("rating", "Rating", { choices: [[1, "1 star"], [2, "2 stars"], [3, "3 stars"], [4, "4 stars"], [5, "5 stars"]] }),
      ], async ({ rating }) => {
        await api("/feedback/" + encodeURIComponent(item.id), "PUT", { rating: Number(rating) });
        notice("Rating saved.");
      }));
    }
    if (controls.length) card.append(actions(...controls));
    grid.append(card);
  }
  return grid;
}

function updateShelfControls(shelf) {
  const row = shelf.querySelector(".shelf-row");
  const remaining = row.scrollWidth - row.clientWidth - row.scrollLeft;
  shelf.querySelector(".shelf-prev").disabled = row.scrollLeft <= 1;
  shelf.querySelector(".shelf-next").disabled = remaining <= 1;
}

const browseGenres = [
  ["all", "All genres"],
  ["featured", "Recommended for you"],
  ["educational", "Learn something new"],
  ["stories", "Storytime"],
  ["adventure", "Big adventures"],
  ["mystery", "Solve a mystery"],
  ["science", "Space & science"],
  ["wildlife", "Amazing animals & nature"],
];

const educationalSamples = new Set(["b05", "b08", "v01", "v02", "v03", "v05", "v06", "v08"]);
const storySamples = new Set([
  "b01", "b02", "b03", "b04", "b06", "b07",
  "real-wild-robot", "real-dinosaurs-before-dark", "real-midnight-on-the-moon",
  "real-dolphins-at-daybreak", "real-afternoon-on-the-amazon",
]);

function matchesBrowseGenre(item, genre) {
  const topics = new Set(item.topics);
  switch (genre) {
    case "featured":
      return item.id.startsWith("combined-");
    case "educational":
      return educationalSamples.has(item.id) || topics.has("educational") ||
        item.metadata?.genre === "educational";
    case "stories":
      return storySamples.has(item.id) ||
        ["fiction", "fantasy", "fairy tales", "fables", "myths"].some((topic) => topics.has(topic));
    case "adventure":
    case "mystery":
      return topics.has(genre);
    case "science":
      return ["science", "engineering", "space"].some((topic) => topics.has(topic));
    case "wildlife":
      return ["animals", "nature", "ocean"].some((topic) => topics.has(topic));
    default:
      return true;
  }
}

function catalogueShelves(items, age, filters) {
  const groups = new Map();
  const genre = filters.get("genre");
  for (const item of items) {
    const featured = (genre === "all" || genre === "featured") && item.id.startsWith("combined-");
    const topic = featured ? "featured" : item.topics[0]?.trim().toLowerCase() || "";
    if (!groups.has(topic)) groups.set(topic, []);
    const group = groups.get(topic);
    if (featured && item.id === "combined-f1bc6526f6696075") group.unshift(item);
    else group.push(item);
  }
  const topics = [...groups.keys()].filter((topic) => topic && topic !== "featured").sort((a, b) => a.localeCompare(b));
  if (groups.has("featured")) topics.unshift("featured");
  if (groups.has("")) topics.push("");

  const shelves = [];
  for (const topic of topics) {
    const topicNames = {
      featured: "Recommended for you", animals: "Amazing animals", adventure: "Big adventures",
      engineering: "Build it!", fantasy: "Magic & make-believe", mystery: "Mystery club",
      nature: "Explore nature", ocean: "Under the sea", space: "Space explorers",
    };
    const label = Object.hasOwn(topicNames, topic) ? topicNames[topic] :
      topic ? topic[0].toUpperCase() + topic.slice(1) : "More to explore";
    const shelfId = "topic-shelf-" + shelves.length;
    const shelf = element("section", undefined, "catalogue-shelf");
    const title = element("h2", label);
    title.id = shelfId + "-title";
    const row = cards(groups.get(topic), age, null, filters);
    row.id = shelfId + "-row";
    row.classList.add("shelf-row");
    row.tabIndex = 0;
    row.setAttribute("role", "region");
    row.setAttribute("aria-labelledby", title.id);

    function arrow(symbol, direction, className, description) {
      const control = element("button", symbol, className);
      control.type = "button";
      control.setAttribute("aria-label", description + " " + label.toLowerCase());
      control.setAttribute("aria-controls", row.id);
      control.addEventListener("click", () => {
        const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
        row.scrollBy({ left: direction * row.clientWidth * 0.85, behavior: reduceMotion ? "instant" : "smooth" });
      });
      return control;
    }

    const controls = actions(
      arrow("←", -1, "shelf-prev", "Previous"),
      arrow("→", 1, "shelf-next", "More"),
    );
    const header = element("div", undefined, "shelf-header");
    header.append(title, controls);
    shelf.append(header, row);
    row.addEventListener("scroll", () => updateShelfControls(shelf), { passive: true });
    shelves.push(shelf);
  }
  return shelves;
}

async function send(message) {
  if (state.pending || !message.trim()) return;
  state.pending = true;
  const submit = byId("chat-form").querySelector("button");
  submit.disabled = true;
  addMessage(message, true);
  try {
    const result = await api("/chat", "POST", { message });
    addMessage(result.reply);
    if (result.items?.length) conversation.append(cards(result.items, result.age));
    conversation.scrollTop = conversation.scrollHeight;
  } catch (error) {
    addMessage(error.message);
  } finally {
    state.pending = false;
    submit.disabled = false;
    byId("message").focus();
  }
}

async function refreshAccount() {
  const { user, parent_mode: parentMode } = await api("/profile");
  state.user = user;
  const tab = byId("account-tab");
  tab.textContent = user ? "Account" : "Sign in";
  tab.href = user ? "/#account" : "/sign-in";
  renderAccount(parentMode);
}

function renderAccount(parentMode) {
  state.disposeParent?.();
  state.disposeParent = null;
  account.replaceChildren();
  const user = state.user;
  if (!user) return;
  account.className = "account-active";
  const header = element("header", undefined, "surface account-header");
  const identity = element("div");
  const role = user.role === "child" ? "Reader" : user.role[0].toUpperCase() + user.role.slice(1);
  identity.append(element("h2", user.name || user.username), element("span", role, "badge account-role"));
  if (user.name && user.name !== user.username) identity.append(element("p", "@" + user.username, "meta"));
  header.append(identity, button("Sign out", async () => {
    await api("/logout", "POST", {});
    location.assign("/sign-in");
  }));
  account.append(header);
  if (user.role === "parent") account.append(parentPanel(parentMode));
  if (["child", "parent"].includes(user.role)) {
    const profileFields = [field("name", "Display name", { value: user.name, required: false })];
    if (user.role === "child") profileFields.push(field("age", "Age", { type: "number", value: user.age, required: false }));
    const settings = section("Profile", form("Save profile", profileFields, async (data) => {
      data.age = data.age ? Number(data.age) : null;
      await api("/profile", "PATCH", data);
      await refreshAccount();
      notice("Profile updated.");
    }));
    account.append(settings);
    if (user.role === "child") account.append(activityPanel("", user.age));
    account.append(disclosure("Account settings",
      button("Delete my account", async () => {
        if (!confirm("Permanently delete your account, saved items, and chat history?")) return;
        await api("/profile", "DELETE", {});
        location.assign("/sign-in");
      }),
    ));
  }
  if (user.role === "admin") account.append(adminPanel());
  if (["admin", "moderator"].includes(user.role)) account.append(moderatorPanel());
}

function activityLink(item, age) {
  const link = element("a", item.title);
  link.href = "/details/" + encodeURIComponent(item.id) + "?age=" + encodeURIComponent(age);
  return link;
}

function childChatPanel(child, base) {
  const transcript = element("div", undefined, "conversation");
  transcript.setAttribute("aria-live", "polite");
  transcript.append(element("p", greeting));
  const prompt = form("Send", [field("message", "Message for " + (child.name || child.username))],
    async ({ message }, control) => {
      transcript.append(element("p", message));
      control.reset();
      const result = await api(base + "/chat", "POST", { message });
      transcript.append(element("p", result.reply));
      if (result.items?.length) {
        transcript.append(cards(result.items, result.age, base + "/favourites"));
      }
    });
  const panel = disclosure("Chat for " + (child.name || child.username), transcript, prompt,
    button("Start a new chat for this child", async () => {
      if (prompt.querySelector("button").disabled) return;
      await api(base + "/chat/reset", "POST", {});
      transcript.replaceChildren(element("p", greeting));
      prompt.reset();
    }));
  return panel;
}

function activityPanel(prefix, age, showHeading = true) {
  const entries = element("div");
  const favourites = prefix + "/favourites";
  const loadFavourites = async () => {
    const response = await api(favourites);
    displayList(entries, response.favourites, "No favourites yet.", (item) =>
      actions(activityLink(item, age), button("Remove", async () => {
        await api(favourites + "/" + encodeURIComponent(item.id), "DELETE", {});
        await loadFavourites();
      })),
    );
  };
  const controls = actions(
    button("Favourites", loadFavourites),
    button("Chat history", async () => {
      const response = await api(prefix + "/history");
      displayList(entries, response.history, "No chat history yet.", (item) => {
        const entry = element("div");
        entry.append(element("span", item.created_at + " · " + item.message + " · " + item.outcome.replace("_", " ")));
        if (item.items.length) entry.append(actions(...item.items.map((title) => activityLink(title, item.age))));
        return entry;
      });
    }),
  );
  if (showHeading) return section("Activity", controls, entries);
  const panel = element("div");
  panel.append(controls, entries);
  return panel;
}

function disclosure(label, ...content) {
  const details = element("details", undefined, "account-disclosure");
  const body = element("div", undefined, "disclosure-body");
  body.append(...content);
  details.append(element("summary", label), body);
  return details;
}

function parentPanel(initial) {
  let configured = initial.configured;
  let timer;
  let requestVersion = 0;
  const modeStatus = element("span", "Locked", "badge mode-status");
  modeStatus.setAttribute("role", "status");
  const locked = element("div", undefined, "parent-access");
  const tools = element("div", undefined, "parent-tools");
  const childList = element("div", undefined, "linked-children");
  const lock = button("Lock Parent Mode", async () => {
    await api("/parent/lock", "POST", {});
    showLocked(true);
  });

  const showLocked = (focus = false) => {
    clearTimeout(timer);
    ++requestVersion;
    childList.replaceChildren();
    add.querySelector("form").reset();
    add.open = false;
    tools.hidden = true;
    lock.hidden = true;
    modeStatus.textContent = "Locked";
    modeStatus.classList.remove("is-unlocked");
    const pin = field("pin", configured ? "Six-digit PIN" : "Choose a six-digit PIN", { type: "password" });
    const pinInput = pin.querySelector("input");
    pinInput.inputMode = "numeric";
    pinInput.maxLength = 6;
    pinInput.pattern = "[0-9]{6}";
    const fields = [pin];
    if (!configured) fields.push(field("password", "Account password", { type: "password" }));
    locked.replaceChildren(
      element("p", configured ? "Enter your PIN to access linked child profiles and activity." :
        "Set a PIN to protect access to your linked child profiles and activity.", "meta"),
      form(configured ? "Unlock Parent Mode" : "Set PIN", fields, async (data) => {
        await api("/parent/pin", "POST", data);
        const { parent_mode: current } = await api("/profile");
        configured = current.configured;
        await showUnlocked(current.remaining);
        lock.focus();
      }),
    );
    locked.hidden = false;
    if (focus) pinInput.focus();
  };

  const loadChildren = async () => {
    const version = ++requestVersion;
    const response = await api("/parent/children");
    if (version !== requestVersion) return;
    childList.replaceChildren(...response.children.map((child) => childCard(child, loadChildren)));
    if (!response.children.length) childList.append(element("p", "No linked children yet. Select Add a child profile to get started."));
  };

  const showUnlocked = async (remaining) => {
    if (!remaining) { showLocked(); return; }
    clearTimeout(timer);
    timer = setTimeout(() => showLocked(), remaining * 1000);
    locked.hidden = true;
    tools.hidden = false;
    lock.hidden = false;
    modeStatus.textContent = "Unlocked";
    modeStatus.classList.add("is-unlocked");
    await loadChildren();
  };
  const add = disclosure("Add a child profile", form("Add child profile", [
    field("username", "Child username"),
    field("password", "Child password", { type: "password", autocomplete: "new-password" }),
    field("name", "Display name", { required: false }),
    field("age", "Child age", { type: "number" }),
  ], async (data, control) => {
    data.age = Number(data.age);
    await api("/parent/children", "POST", data);
    control.reset();
    add.open = false;
    await loadChildren();
    add.querySelector("summary").focus();
    notice("Child profile added.");
  }));
  const childrenHeading = element("h3", "Linked children");
  tools.append(childrenHeading, childList, add);
  const title = element("h2", "Parent Mode");
  const panel = element("section", undefined, "panel parent-mode");
  panel.append(actions(title, modeStatus, lock), locked, tools);
  state.disposeParent = () => { clearTimeout(timer); ++requestVersion; };
  showLocked();
  if (initial.remaining) run(() => showUnlocked(initial.remaining))();
  return panel;
}

function childCard(child, reload) {
  const base = "/parent/children/" + child.id;
  const library = element("div", undefined, "child-library");
  const card = element("article", undefined, "child-profile");
  const title = element("h4", child.name || child.username);
  const browse = disclosure("Browse for this child", library);
  browse.addEventListener("toggle", run(async () => {
    if (!browse.open || library.childElementCount) return;
    const { items } = await api("/catalogue?age=" + child.age);
    library.replaceChildren(items.length ? cards(items, child.age, base + "/favourites") :
      element("p", "No reviewed items are available for this age."));
  }));
  card.append(actions(title, element("span", "Age " + child.age, "badge")),
    childChatPanel(child, base), browse, disclosure("Activity", activityPanel(base, child.age, false)),
    disclosure("Manage profile", form("Update child profile", [
      field("name", "Display name", { value: child.name, required: false }),
      field("age", "Age", { type: "number", value: child.age }),
    ], async (data) => {
      data.age = Number(data.age);
      await api(base, "PATCH", data);
      await reload();
      notice("Child profile updated.");
    }), button("Delete child profile", async () => {
      if (!confirm("Remove this child profile? It will be deleted if you are its only linked parent.")) return;
      await api(base, "DELETE", {});
      await reload();
      notice("Child profile removed.");
    })),
  );
  return card;
}

function adminPanel() {
  const results = element("div");
  const link = (label, method) => form(label, [
    field("parent", "Parent account ID", { type: "number", min: 1, max: 1000000000 }),
    field("child", "Child account ID", { type: "number", min: 1, max: 1000000000 }),
  ], async ({ parent, child }) => {
    await api("/admin/links/" + parent + "/" + child, method, {});
    notice("Parent–child links updated.");
  });

  const search = async ({ q }) => {
    const { accounts } = await api("/admin/accounts?q=" + encodeURIComponent(q));
    results.replaceChildren();
    if (!accounts.length) results.append(element("p", "No accounts found."));
    for (const profile of accounts) {
      const title = profile.username + " · ID " + profile.id + (profile.suspended ? " · Suspended" : "");
      if (profile.id === state.user.id) {
        results.append(element("p", title + " · Current admin"));
        continue;
      }
      const path = "/admin/accounts/" + profile.id;
      results.append(section(title,
        form("Save role or reset password", [
          field("role", "Role", { choices: ["child", "parent", "moderator", "admin"], value: profile.role }),
          field("password", "Replacement password", { type: "password", autocomplete: "new-password", required: false }),
        ], async (data) => {
          if (!data.password) delete data.password;
          await api(path, "PATCH", data);
          await search({ q });
        }),
        actions(
          button(profile.suspended ? "Restore account" : "Suspend account", async () => {
            await api(path, "PATCH", { suspended: !profile.suspended });
            await search({ q });
          }),
          button("Delete account", async () => {
            if (!confirm("Permanently delete " + profile.username + "?")) return;
            await api(path, "DELETE", {});
            await search({ q });
          }),
        ),
      ));
    }
  };
  return section("Administration", form("Find accounts", [
    field("q", "Username or display name", { required: false }),
  ], search), results, link("Link parent and child", "PUT"), link("Remove link", "DELETE"));
}

function moderatorPanel() {
  const results = element("div");
  const load = async () => {
    const { items } = await api("/moderator/catalogue");
    displayList(results, items, "The catalogue is empty.", (item) => {
      const path = "/moderator/catalogue/" + encodeURIComponent(item.id);
      const controls = [button("Delete", async () => {
        if (!confirm("Permanently delete " + item.title + "?")) return;
        await api(path, "DELETE", {});
        await load();
      })];
      if (item.reviewed) controls.unshift(button("Withdraw review", async () => {
        await api(path, "PATCH", { reviewed: false });
        await load();
      }));
      else if (item.url) controls.unshift(form("Approve reviewed ages", [
        field("min_age", "Minimum age", { type: "number", min: 0, max: 120, value: item.min_age }),
        field("max_age", "Maximum age", { type: "number", min: 0, max: 120, value: item.max_age }),
      ], async (data) => {
        await api(path, "PATCH", { reviewed: true, min_age: Number(data.min_age), max_age: Number(data.max_age) });
        await load();
      }));
      const edit = element("details");
      const metadata = JSON.parse(item.metadata);
      const metadataLabels = {
        author: "Author", publisher: "Publisher", pages: "Pages", isbn: "ISBN",
        channel: "Channel", duration_label: "Duration", published_year: "Publication year",
      };
      const format = field("kind", "Format", { choices: ["book", "video"], value: item.kind });
      const source = field("url", "HTTPS source link", { type: "url", value: item.url, required: false });
      const extraFields = element("div");
      const refreshMetadata = () => {
        const kind = format.querySelector("select").value;
        const changed = kind !== item.kind || source.querySelector("input").value !== item.url;
        const keys = kind === "book" ? ["author", "publisher", "pages", "isbn"] : ["channel", "duration_label"];
        keys.push("published_year");
        extraFields.replaceChildren(...keys.map((key) => field("metadata." + key, metadataLabels[key], {
          value: changed ? "" : metadata[key], required: false,
        })));
      };
      format.addEventListener("change", refreshMetadata);
      source.addEventListener("change", refreshMetadata);
      refreshMetadata();
      edit.append(element("summary", "Edit catalogue details"), form("Save catalogue details", [
        field("title", "Title", { value: item.title }),
        format,
        field("description", "Description", { value: item.description }),
        field("topics", "Topics (comma separated)", { value: item.topics.join(", ") }),
        source,
        field("min_age", "Minimum age", { type: "number", min: 0, max: 120, value: item.min_age, required: false }),
        field("max_age", "Maximum age", { type: "number", min: 0, max: 120, value: item.max_age, required: false }),
        extraFields,
      ], async (data) => {
        data.topics = data.topics.split(",").map((topic) => topic.trim().toLowerCase()).filter(Boolean);
        data.min_age = data.min_age === "" ? null : Number(data.min_age);
        data.max_age = data.max_age === "" ? null : Number(data.max_age);
        data.metadata = {};
        for (const key of Object.keys(data).filter((name) => name.startsWith("metadata."))) {
          data.metadata[key.slice(9)] = data[key];
          delete data[key];
        }
        await api(path, "PATCH", data);
        await load();
        notice("Details saved. Review pending items again before they can appear in recommendations.");
      }));
      const ageLabel = item.reviewed ? " · Ages " : " · Proposed ages ";
      return actions(element("span", item.title + (item.reviewed ? " · Reviewed" : " · Pending") +
        (item.min_age != null && item.max_age != null ? ageLabel + item.min_age + "–" + item.max_age : "")),
        ...controls, edit);
    });
  };
  let lookupToken = "";
  const entry = form("Add pending item", [
    field("title", "Title"), field("kind", "Format", { choices: ["book", "video"] }),
    field("description", "Description"),
    field("topics", "Topics (comma separated)"),
    field("url", "HTTPS source link", { type: "url" }),
    field("min_age", "Minimum age", { type: "number", min: 0, max: 120, required: false }),
    field("max_age", "Maximum age", { type: "number", min: 0, max: 120, required: false }),
  ], async (data, control) => {
    data.topics = data.topics.split(",").map((topic) => topic.trim().toLowerCase()).filter(Boolean);
    data.min_age = data.min_age === "" ? null : Number(data.min_age);
    data.max_age = data.max_age === "" ? null : Number(data.max_age);
    if (lookupToken) data.lookup_token = lookupToken;
    await api("/moderator/catalogue", "POST", data);
    lookupToken = "";
    control.reset();
    notice("Added as pending. Review the source and suitable ages before approval.");
    await load();
  });
  const suggestions = element("div");
  const lookup = form("Look up", [
    field("kind", "Provider", { choices: [["book", "Open Library"], ["video", "YouTube"]] }),
    field("q", "Book title, ISBN, or YouTube link"),
  ], async ({ kind, q }) => {
    suggestions.replaceChildren();
    const query = new URLSearchParams({ kind, q });
    const { items } = await api("/moderator/catalogue/lookup?" + query);
    displayList(suggestions, items, "No matching records found.", (item) =>
      button("Use " + item.title, () => {
        const fields = entry.elements;
        fields.title.value = item.title;
        fields.kind.value = item.kind;
        fields.description.value = item.description;
        fields.url.value = item.url;
        fields.topics.value = "";
        fields.min_age.value = "";
        fields.max_age.value = "";
        lookupToken = item.lookup_token;
        notice("Metadata loaded. Add a description if needed and choose the item’s topics.");
        fields.description.focus();
      }),
    );
  });
  for (const name of ["url", "kind"]) {
    entry.elements[name].addEventListener("input", () => { lookupToken = ""; });
  }
  return section("Catalogue moderation",
    section("Look up a book or video", lookup, suggestions),
    section("Add catalogue item", entry,
      element("p", "Topics: space, animals, ocean, nature, engineering, mystery, adventure.", "meta")),
    button("Load catalogue", load), results);

}

function setupMainPage() {
  for (const tab of document.querySelectorAll("[data-page]")) {
    tab.addEventListener("click", (event) => {
      if (tab.dataset.page === "account") {
        if (!state.user) return;
        event.preventDefault();
      }
      notice("");
      for (const page of document.querySelectorAll(".page")) page.hidden = page.id !== tab.dataset.page;
      for (const other of document.querySelectorAll("[data-page]")) other.removeAttribute("aria-current");
      tab.setAttribute("aria-current", "page");
      if (tab.dataset.page === "browse") {
        if (browseRequest === 0) run(loadCatalogue)();
        else document.querySelectorAll(".catalogue-shelf").forEach(updateShelfControls);
      }
    });
  }
  byId("chat-form").addEventListener("submit", run(async () => {
    if (state.pending) return;
    const message = byId("message");
    const value = message.value;
    message.value = "";
    await send(value);
  }));
  for (const prompt of document.querySelectorAll("[data-prompt]")) {
    prompt.addEventListener("click", run(() => send(prompt.dataset.prompt)));
  }
  byId("reset").addEventListener("click", run(async () => {
    if (state.pending) return;
    await api("/chat/reset", "POST", {});
    conversation.replaceChildren();
    addMessage(greeting);
  }));
  const browseForm = byId("browse-form");
  const genreField = field("genre", "Genre", { choices: browseGenres });
  const genreSelect = genreField.querySelector("select");
  const query = new URLSearchParams(location.search);
  const savedGenre = query.get("genre");
  if (browseGenres.some(([value]) => value === savedGenre)) genreSelect.value = savedGenre;
  browseForm.insertBefore(genreField, browseForm.querySelector('button[type="submit"], button'));
  const browseStatus = byId("catalogue-status");
  let searchTimer;
  let browseRequest = 0;

  async function loadCatalogue() {
    clearTimeout(searchTimer);
    const requestId = ++browseRequest;
    const filters = new URLSearchParams(new FormData(browseForm));
    const age = filters.get("age");
    if (!age) filters.delete("age");
    const genre = genreSelect.value;
    const { items: eligible } = await api("/catalogue?" + filters);
    const items = eligible.filter((item) => matchesBrowseGenre(item, genre));
    if (requestId !== browseRequest) return;
    browseStatus.textContent = items.length
      ? items.length + (items.length === 1 ? " item shown" : " items shown")
      : genre === "featured" ? "No reviewed picks match these filters." : "No items match your search.";
    if (items.length) {
      const shelves = catalogueShelves(items, age, filters);
      byId("catalogue").replaceChildren(...shelves);
      shelves.forEach(updateShelfControls);
    } else {
      byId("catalogue").replaceChildren(button("Clear filters", async () => {
        browseForm.elements.q.value = "";
        browseForm.elements.kind.value = "either";
        genreSelect.value = "all";
        browseForm.elements.age.value = "";
        await loadCatalogue();
      }));
    }
  }

  window.addEventListener("resize", () => {
    if (!byId("browse").hidden) document.querySelectorAll(".catalogue-shelf").forEach(updateShelfControls);
  });
  browseForm.addEventListener("submit", run(loadCatalogue));
  browseForm.addEventListener("change", run(loadCatalogue));
  browseForm.elements.q.addEventListener("input", () => {
    clearTimeout(searchTimer);
    browseRequest++;
    searchTimer = setTimeout(run(loadCatalogue), 250);
  });

  browseForm.elements.age.value = query.get("age") || "";
  browseForm.elements.q.value = query.get("q") || "";
  const kind = query.get("kind");
  if (["either", "book", "video"].includes(kind)) browseForm.elements.kind.value = kind;
  if (location.hash === "#browse") document.querySelector('[data-page="browse"]').click();

  addMessage(greeting);
  run(async () => {
    await refreshAccount();
    if (location.hash === "#account") {
      if (state.user) byId("account-tab").click();
      else location.replace("/sign-in");
    }
  })();
}

function setupAuthPage(control) {
  const registering = control.dataset.mode === "register";
  if (registering) {
    const { parent_for_child: parent, parent_adult: adult, age } = control.elements;
    const updateParentFields = () => {
      byId("parent-confirmation").hidden = !parent.checked;
      adult.disabled = !parent.checked;
      adult.required = parent.checked;
      age.required = parent.checked;
      byId("age-label").textContent = parent.checked ? "Child’s age" : "Child’s age (optional)";
    };
    parent.addEventListener("change", updateParentFields);
    updateParentFields();
  }
  control.addEventListener("submit", run(async () => {
    notice("");
    const data = Object.fromEntries(new FormData(control));
    if (registering) {
      data.age = data.age === "" ? null : Number(data.age);
      data.parent_for_child = control.elements.parent_for_child.checked;
      data.parent_adult = data.parent_for_child && control.elements.parent_adult.checked;
      await api("/register", "POST", data);
      location.assign("/sign-in?created=1");
    } else {
      await api("/login", "POST", data);
      location.assign("/#account");
    }
  }));
}

const authForm = byId("auth-form");
if (authForm) setupAuthPage(authForm);
else if (conversation) setupMainPage();
document.querySelectorAll("img[data-art-fallback]").forEach(useArtworkFallback);
