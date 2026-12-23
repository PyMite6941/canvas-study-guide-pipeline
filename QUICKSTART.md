# Quick start (no coding needed)

This takes about 15 minutes the first time. After that, making a study guide is a few clicks.

## What you need

- A Windows computer
- Google Chrome, signed in to your school's Canvas
- An account with at least one AI provider that works with OmniRoute (several have free tiers)

## 1. Download

On this page, click the green **Code** button, then **Download ZIP**. Unzip it somewhere easy to
find, like your Documents folder.

## 2. Run setup

Open the folder and double-click **Start Here.bat**.

If Windows shows "Windows protected your PC", click **More info**, then **Run anyway**. The
scripts are plain text, so you can open any of them and read what they do first.

Setup installs what it needs and asks a few questions:

1. **Your Canvas address.** Copy it from your browser's address bar, for example
   `https://myschool.instructure.com`.
2. **Your courses.** Give each course a short name, like `history1`, plus its course number. The
   number is in the address when you open the course: `.../courses/12345`.
3. **Writing style samples.** Copy 10 or more of your own past answers, one per line, like
   `Q: What was the Stamp Act? A: A tax on paper goods the colonists hated.`, then press Enter.
   You can skip this and add samples later.
4. **OmniRoute** (the program that connects to the AI). A page opens in your browser:
   - set a password,
   - under **Providers**, add an AI provider,
   - under **API Keys**, create a key, copy it, and paste it into the setup window.

   Setup then asks which AI models to use and sets them up for you.

When it says **Setup done**, you're ready.

## 3. Make a study guide

Double-click **Study Helper.bat**. A menu opens:

```
1) New study guide (add questions + course material)
2) Make / remake a study guide
3) Open a finished study guide
4) Check that everything works
...
```

1. Choose **1**. Pick the course and type the module number.
2. Copy the study-guide questions from Canvas or the Word file, then press Enter.
3. Copy the module's pages from Canvas, one page at a time, pressing Enter after each one.
4. Say **Y** to make the guide. It takes 2–5 minutes.

When it finishes, the study guide is **already copied to your clipboard**. Paste it into Google
Docs or Word with Ctrl+V. It's also saved in the `out` folder.

## The easiest way: let it watch Downloads

Download a module's study guide from Canvas the way you normally would. Within about 5 minutes
the helper picks it up and reads that module from Canvas. It then writes the guide and puts a
filled-in copy in **Downloads\Completed Study Guides**. Study guides you already filled in
yourself are left alone.

You can also open the dashboard, pick the course and module under **New study guide**, and click
**Create + fill in**. The study guide is downloaded from Canvas for you.

## What the results mean

- **Grade (out of 100):** checks that every question is answered, that the answers match the course
  material, that the style is short and plain, and that there's no filler wording.
- **"Not covered in the materials":** the course pages you gave it don't answer that question.
  Look it up in your textbook or ask your teacher. The tool won't guess.
- Always read the guide yourself. It's a starting point for studying, not something to hand in.

## Removing it

Double-click **Uninstall.bat**. Choose **1** to remove only the programs and keep your study
guides, or **2** to remove everything, including the folder. Nothing is deleted until you choose,
and option 2 also asks you to type `DELETE`.

## If something goes wrong

| Problem | Fix |
|---|---|
| "AI router NOT running" | Menu option **5** |
| Canvas login expired | Sign in to Canvas in Chrome, then menu option **6** |
| Not sure what's wrong | Menu option **4** checks everything and says what to fix |
