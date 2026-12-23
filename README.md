# Snag

Paste a link, get the video. Built for the iPhone, works in any browser.

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/matthewcodergamer/disc/tree/snag)

## Put it online

Tap the button, sign in with GitHub, then tap **Apply**. After a few minutes the site is at
`https://snag-matthewcoder.onrender.com`. If that name is taken, Render adds a few letters to it.

On the iPhone, open the link in Safari and use Share, then Add to Home Screen.

Render's free plan sleeps after 15 minutes without a visit, so the first video after a break takes about a
minute longer. It includes 5 GB of downloads a month.

## Save from inside Safari

Some sites turn away cloud servers but are happy with your phone. The Safari button puts **Save video** on the page
you're watching and downloads over the phone's own connection.

1. Install [Userscripts](https://apps.apple.com/app/userscripts/id1463298887), a free Safari extension.
2. Turn it on in Safari's extension settings and allow it on all websites.
3. Open `https://snag-matthewcoder.onrender.com/snag.user.js` and choose Install from the Userscripts menu.

It can't save from YouTube, which never gives the page a file.

## Let your Mac do the downloading

YouTube, TikTok and others often turn away cloud servers. Set your Mac up once and it downloads over your home
internet instead, while the link on your phone stays the same. On the Mac, paste this into Terminal:

```bash
curl -fsSL https://snag-matthewcoder.onrender.com/mac | bash
```

Then point the phone's camera at the code it shows. If Snag is already on the Home Screen, delete it and add it again
after scanning.

- It keeps its files in `~/Snag` and starts when you log in. The Mac has to be on and awake.
- Only phones that scanned the code can use the Mac, and it won't open addresses on your home network.
- It plays pages in a real browser when that's the only way to find an embedded video.
- To remove it: `curl -fsSL https://snag-matthewcoder.onrender.com/mac | bash -s remove`

Videos go from the Mac to the phone through a free Cloudflare quick tunnel, so they don't use Render's allowance.

## What it can and can't get

- Posts and videos from the sites [yt-dlp supports](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md).
- Pages with a video inside them, including players nested in frames and HLS or DASH streams.
- Not copy-protected video (Netflix, Disney+ and similar), private posts, or anything behind a login.

Only download videos you have the right to keep.

## When a site stops working

Sites change often and yt-dlp follows them. In Render choose **Manual Deploy**, then **Clear build cache & deploy**
to pick up the newest version. The Mac updates itself every day.

## Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `SNAG_MAX_MB` | `1500` | Largest video allowed |
| `SNAG_WORKERS` | `2` | Downloads at the same time |
| `SNAG_CONVERT` | off | Set to `1` to convert formats Photos can't open (the Mac does this) |
