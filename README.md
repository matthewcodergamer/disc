# Snag

Paste a link, get the video. Built for the iPhone, works in any browser.

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/matthewcodergamer/disc/tree/snag)

## Put it online

Tap the button, sign in with GitHub, then tap **Apply**. After a few minutes the site is at
`https://snag-matthewcoder.onrender.com`. If that name is taken, Render adds a few letters to it.

On the iPhone, open the link in Safari and use Share, then Add to Home Screen.

Render's free plan sleeps after 15 minutes without a visit, so the first video after a break takes about a
minute longer. It includes 5 GB of downloads a month.

## Run it on a Mac

YouTube often refuses cloud servers. Running Snag at home avoids that, and there is no monthly limit. Paste this into Terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/matthewcodergamer/disc/snag/mac.sh | bash
```

It prints a code to scan with the phone. The link changes each time and works while the window is open.

## What it can and can't get

- Posts and videos from the sites [yt-dlp supports](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md).
- Pages with a video inside them, including players nested in frames and HLS or DASH streams.
- Not copy-protected video (Netflix, Disney+ and similar), private posts, or anything behind a login.

Only download videos you have the right to keep.

## When a site stops working

Sites change often and yt-dlp follows them. In Render choose **Manual Deploy**, then **Clear build cache & deploy**
to pick up the newest version. The Mac command always fetches the newest one.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `SNAG_MAX_MB` | `1500` | Largest video allowed |
| `SNAG_WORKERS` | `2` | Downloads at the same time |
| `SNAG_CONVERT` | off | Set to `1` to convert formats Photos can't open (needs a fast computer) |
