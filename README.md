# ChatterBox

A local FYP prototype for recommending curated books and videos to children aged 6–12. The backend uses Python, Flask and SQLite. The responsive browser interface uses HTML, CSS and JavaScript.

## Run the prototype

On the FYP workstation, run `.\run.ps1` from this folder to use the bundled runtime and prepared Flask dependencies. Use `.\run.ps1 -Mode admin`, `.\run.ps1 -Mode train`, or `.\run.ps1 -Mode test` for the other workflows.

For a fresh checkout on another computer, use Python 3.11 or later:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Open [ChatterBox](http://127.0.0.1:5000). The homepage opens the chatbot. Choose **Space videos** and reply **9** to try it. Select **Browse** to see the reviewed catalogue in topic rows, and choose an age to narrow the results if needed. The chat remembers the format and topic, filters the catalogue using the age, and displays the highest-scoring eligible results. Browse lets you search by title or topic and filter books and videos by age. The database is created in `instance/` on first run. The checked-in model is ready to use.

### Demo the account workflows

Use fictional credentials and names for the prototype.

1. Open **Sign in → Create an account** to register a child account. If a parent or guardian creates it, select the parent checkbox, confirm they are 18 or older, and select the child’s age. Sign in, ask for space videos, save a result, rate it, then open **Account → Activity**.
2. Create a separate account in the browser for the parent. In another PowerShell window, create an administrator using the command below. If the development server is already running, both commands resolve the same database from this folder.
3. Sign in as the administrator. Find the parent account, set its role to **parent** after verifying the demo identity, and link the parent and child using their account IDs. You can also give a separate account the **moderator** role.
4. Sign in as the parent. Set a six-digit PIN with the parent's password. In **Parent Mode**, open **Chat for [child]** on a linked profile. Chat uses that child's profile age, and their recommendations are saved under **Activity → Chat history**. Eligible recommendations in history and favourites link to their detail pages.
5. Ask a follow-up after a recommendation, such as **Tell me about the first one**. After selecting a title, ask **How long is it?** or **Who made it?** to use the same title.
5. Sign in as the moderator. Add a pending item and approve its age range after reviewing the link. Check that a guest can browse it at an eligible age. Withdraw approval to take it out of results immediately.

```powershell
.\.venv\Scripts\python.exe -m flask --app app:create_app create-admin admin
```

For the local demo, an admin assigns the parent role after an out-of-app identity check. The app has no external identity verification integration. Loopback is the intended runtime for the Flask development server. Use `FYP_SECRET_KEY` with a stable private value if sessions need to survive server restarts. The prototype settings and synthetic data are intended for project demos.

## Recommendation pipeline

1. **NLP** extracts age, format and known topic aliases from English text. Clarification replies update the same session. The supported topics are space, animals, ocean, nature, engineering, mystery and adventure.
2. **Eligibility** is a server-side SQL gate. The target age must be 6–12. Catalogue candidates must have passed review and have valid integer age bounds containing that age. If the request specifies a format, it must match. Explicit supported topics restrict the candidate pool to matching titles. The no-match response keeps the age gate in effect.
3. **Feature encoding** measures topic match, primary topic match, coverage, age proximity to the middle of the reviewed range, topic specificity, content type and per-topic match flags.
4. **ANN** uses one 10-unit tanh hidden layer and a sigmoid scoring output. Full-batch gradient descent optimises binary cross-entropy over query–item relevance pairs. Eligible candidates are scored and sorted. Results contain up to three items, their relevance scores, and the topics that overlap the request. A score represents estimated relevance within the demo, while age eligibility comes from the SQL gate.
5. **Persistence** stores profiles, role and suspension status, parent–child links, favourites, interaction history, feedback and catalogue review metadata in SQLite. Passwords and Parent PINs use Werkzeug password hashing. Parent Mode requires a timed unlock and checks the link to the child on every request.

## Train and verify

```powershell
.\.venv\Scripts\python.exe train.py
.\.venv\Scripts\python.exe -m unittest -v
```

`catalogue.json` contains fictional catalogue items with author-assigned age ranges and deliberate exclusion cases. `judgements.json` contains author-assigned binary query–item relevance labels. Each specified relevant item is positive and other eligible items in the topic candidate pool are negative. Training and held-out queries differ, although they share a catalogue. The baseline ranks by topic overlap using the same candidate pool. The seed fixes initial weights for reproducibility.

The current run trained on 48 pairs across 12 queries and evaluated six held-out queries. Precision@3 was 0.5556 for the ANN and 0.5000 for the baseline. NDCG@3 was 0.9475 for the ANN and 0.8862 for the baseline. These are synthetic demonstration results and the small split shares items with training. For the report, gather actual reviewed items and independent relevance judgements before drawing conclusions about recommendation quality. User ratings are stored separately from the training data. The normal moderation workflow manages the runtime catalogue. The trainer reads the checked-in catalogue and judgement files, so update both training inputs when preparing a new evaluation.

## API examples

```http
POST /api/chat
Content-Type: application/json

{"message":"Show me space videos"}
```

Response status is `clarify` and the reply asks for age. Preserve the session cookie and send `{"message":"9"}` to the same endpoint. The next response has status `results`, a reply, and an `items` list with item IDs, scores and matching topics. `no_match` indicates that no eligible item matched. `POST /api/chat/reset` clears the conversation preferences.

- `GET /api/catalogue?age=9&kind=video&q=space` browses reviewed eligible items. `GET /api/catalogue/v01?age=9` fetches eligible details.
- `POST /api/register`, `POST /api/login`, `POST /api/logout`, and `GET/PATCH/DELETE /api/profile` manage the session and profile.
- `GET /api/history`, `GET /api/favourites`, `PUT/DELETE /api/favourites/<item_id>`, and `PUT /api/feedback/<item_id>` support child activity. Ratings are integers from 1 to 5.
- `POST /api/parent/pin`, `POST /api/parent/lock`, and `/api/parent/children` support Parent Mode. Individual child history and favourites are under `/api/parent/children/<id>/`.
- `/api/admin/accounts`, `/api/admin/links/<parent_id>/<child_id>`, and `/api/moderator/catalogue` support staff workflows.
- Errors return `{"error":"..."}` with an HTTP status. Invalid input returns 400, missing authentication returns 401, disallowed roles return 403, and unavailable content or links return 404.

## Requirements decisions

This implementation follows the two Word documents in the Week 7 ZIP. The browser-based Week 7 scope resolves the URS references to a native mobile app. SQLite is the database and Python/Flask serves the application. The NLP and ANN can run outside the web app through `recommend.py` and `train.py`. Sample catalogue records carry fictional age-review flags for demo purposes. Actual content is added and approved through moderation with its HTTPS source link and reviewed ages.

## Combined catalogue and details pages

Select a title in Browse or in chatbot results to open its details page. The page uses the selected item and age, and shows the title, description, format, reviewed age range, topics, and available author or video metadata. Direct detail links also enforce the catalogue review and age rules.

On first start after this update, 11 entries from the combined project are imported into new or existing databases as pending. Their proposed ages are provisional. Review their sources and set the actual suitable ages in **Account → Catalogue moderation** before approving them. An import record prevents another startup from restoring deleted entries or resetting moderation decisions. Existing accounts and catalogue entries are preserved.

ChatterBox also seeds five books and five NASA Space Place videos with source links, age guidance, and direct NASA MP4 links. Browse at **age 8** to find all ten. The book pages link to publisher information. Under **Recommended for you**, age-eligible entries from the team import are shown once reviewed. Alice’s Adventures in Wonderland is available at ages 9–12 using Common Sense Media’s age guidance. These catalogue entries are used for browsing and recommendations.

Run `python evaluate_catalogue.py` to evaluate the shipped ANN on eight manually labelled queries using real catalogue titles. The results are in `real_catalogue_evaluation.json` and cover ranking from structured preferences on a fresh demo catalogue. ANN precision@3, recall@3 and nDCG@3 were 0.3750, 0.9375 and 0.8211. The topic-overlap baseline scored 0.4167, 1.0000 and 0.8977. This small benchmark uses author-assigned labels.

## Live catalogue lookup

Under **Account → Catalogue moderation**, choose **Open Library** for book title or ISBN searches, or **YouTube** for an exact video link or ID. Select a result to fill the draft. Add supported topics and a description if the provider did not supply one. Save it as pending, then check the original content and approve an age range before it appears in Browse or Chat. Existing source links cannot be imported twice.

To update an existing entry, use **Load catalogue → Edit catalogue details**. You can update its title, description, format, topics, source, recommended age range and book or video metadata. A modified entry returns to pending until a moderator approves it again.

Open Library requires no key. YouTube can obtain basic title and channel metadata without a key through oEmbed. Set the optional server environment variable `YOUTUBE_API_KEY` to use the YouTube Data API for richer metadata such as description, duration and publication year. Provider lookups require outbound HTTPS from the Flask server. Browse and Chat continue to work from the reviewed SQLite catalogue when a provider is unavailable.
