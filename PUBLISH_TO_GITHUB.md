# Publishing V9 to GitHub (newbie guide)

Your existing repository is at:

    https://github.com/nayan1601/chemx-docs-automation

V9 is a **complete folder replacement**, not a patch. This guide walks you
through pushing it to GitHub from a Windows machine. Pick the workflow that
matches what's installed on your machine.

---

## Option A — GitHub Desktop (easiest, no command line)

This is the simplest path if you've never used Git before.

### One-time setup
1. Download **GitHub Desktop**: https://desktop.github.com/
2. Install and sign in with your GitHub account.

### Steps
1. In GitHub Desktop: **File → Clone repository** → URL tab → paste
   `https://github.com/nayan1601/chemx-docs-automation.git` → choose
   a local folder (e.g. `C:\github\chemx-docs-automation`). Click *Clone*.

2. **Tag the current version so you can always go back.** In GitHub Desktop:
   *History* tab → right-click the latest commit → **Create tag** → name it
   `v8.1.0` → click *Create tag*. Then *Push origin* (top-right).

3. **Wipe the working tree** so nothing stale carries over.
   In File Explorer, open `C:\github\chemx-docs-automation\`. Select all files
   and folders **EXCEPT** the `.git` folder. Delete them.

4. **Copy V9 over the top.**
   - Extract `chemx-docs-automation-v9.tar.gz` (or copy the
     `chemx-docs-automation-v9\` folder you received).
   - Copy **the contents** of that folder (not the folder itself) into
     `C:\github\chemx-docs-automation\`.
   - You should now see `streamlit_input_form.py`, `transaction_docs\`,
     `SETUP_WINDOWS.md`, etc. alongside the `.git\` folder.

5. **Commit and push.** Back in GitHub Desktop:
   - It will show hundreds of changes — that's expected (whole codebase replaced).
   - In the *Summary* box (bottom-left), type:
     `V9.0.0: fresh-deploy redesign (encrypted TOTP, pydantic, self-service auth, in-DB audit, 63 tests)`
   - Click **Commit to main**.
   - Click **Push origin** at the top.

6. **Tag V9.** *History* tab → right-click your new commit → **Create tag** →
   `v9.0.0` → *Create tag* → *Push origin*.

Done. Your GitHub repo is now V9.

---

## Option B — Git Bash / Command Prompt (if Git for Windows is installed)

### One-time setup
1. Install Git for Windows: https://git-scm.com/download/win (default options).
2. Open *Git Bash* (Start menu → Git → Git Bash).

### Steps

```bash
# 1. Get a fresh clone of your current repo
cd /c/github
git clone https://github.com/nayan1601/chemx-docs-automation.git
cd chemx-docs-automation

# 2. Tag the current state as v8.1.0 so it's preserved in GitHub
git tag v8.1.0
git push origin v8.1.0

# 3. Wipe the working tree (KEEPS the .git folder)
git ls-files | xargs rm -f
find . -type d -empty -not -path './.git*' -delete

# 4. Copy V9 contents over.
#    Adjust the source path to wherever you extracted the V9 folder.
cp -r /c/Users/Administrator/Downloads/chemx-docs-automation-v9/. .

# 5. Stage, commit, push.
git add -A
git status        # sanity-check what's changing
git commit -m "V9.0.0: fresh-deploy redesign (encrypted TOTP, pydantic, self-service auth, in-DB audit, 63 tests)"
git tag v9.0.0
git push origin main
git push origin v9.0.0
```

---

## Option C — Web upload (no Git needed, slowest)

This works but is fiddly because GitHub's web UI only handles small batches at
a time. Use Option A or B if you can.

1. Open your repo in a browser: `https://github.com/nayan1601/chemx-docs-automation`
2. Click each file and folder you want to replace → *Delete* → commit message
   → *Commit changes*. Tedious for ~65 files.
3. Use **Add file → Upload files** to upload the V9 contents. GitHub's web
   uploader handles ~100 files at a time. Drag-drop folders.

If your repo has more than a hundred or so files (V9 has ~65, so it's fine),
this works in one or two batches.

---

## Verifying the push worked

1. Visit https://github.com/nayan1601/chemx-docs-automation in a browser.
2. You should see:
   - `streamlit_input_form.py` at the root
   - `SETUP_WINDOWS.md` at the root
   - `DESIGN_V9.md` at the root
   - `transaction_docs/` folder with `crypto.py`, `validation.py`, …
   - `scripts/windows/click_to_run/` folder with the 9 `.bat` files
3. Click the **tags** dropdown (next to the branch dropdown) — you should
   see `v9.0.0` and `v8.1.0`.

---

## Pulling V9 onto your Windows Server after pushing

After V9 is on GitHub, on your production Windows Server:

```cmd
cd C:\chemx-docs-automation
git pull
```

That's it — `git pull` updates the code. Then follow
`SETUP_WINDOWS.md` from Step 1 (re-run `1_INSTALL.bat`) to refresh the
virtual environment with the V9 dependencies (`cryptography` is new in V9).

> If you didn't clone with Git originally, you can either:
> - Delete `C:\chemx-docs-automation\` (after running `8_BACKUP_NOW.bat`)
>   and `git clone` it freshly,
> - Or just re-download the ZIP from GitHub and extract it over the top.

---

## Rolling back to V8.1 if something goes wrong

You tagged `v8.1.0` in step 2, so it's always there:

```bash
cd /c/github/chemx-docs-automation
git checkout v8.1.0    # detached HEAD, but you're now on V8.1 code
```

Or in GitHub Desktop: *History* tab → right-click the v8.1.0 commit → *Reset
current branch to here*.

On the Windows Server, restore the V8.1 backup database (the V9 schema is
incompatible — never try to use the V9 DB with V8 code):

```cmd
cd C:\chemx-docs-automation
git checkout v8.1.0
copy C:\ChemXBackups\<pre-v9-backup>\transaction_docs.db .
del secrets\master.key
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Then restart the Scheduled Task.
