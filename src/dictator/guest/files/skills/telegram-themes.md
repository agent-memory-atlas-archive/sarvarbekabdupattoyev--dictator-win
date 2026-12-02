---
name: telegram-themes
description: Design and apply a good-looking Telegram theme, accent, chat wallpaper or background picture on this Mac (create_app_theme, set_app_appearance, generate_image). Use whenever the user asks for a theme, a style, colors, a wallpaper or a background, including themes inspired by a character, film, brand, season or mood.
---

# Telegram themes

Work only through the appearance tools. Never open Settings, wallpaper windows or theme previews with open_in_app, open_setting or the ui_* actions for this.

## 1. Choose the mood (no questions needed)
- Decide dark or light. Night, neon, cinematic, space, hero and gaming moods are dark; spring, paper, pastel, office and minimal moods are light.
- Pick ONE accent hex: the color that defines the idea. Saturated, mid-bright colors work best: a red like #E23B3B, a blue like #3D7BFF, a green like #2FBF71, an amber like #F2A33A, a violet like #8B5CF6, a pink like #EC4899, a teal like #14B8A6. Avoid near-black, near-white and gray accents.
- Pick the tint: soft (the default, calm and elegant), rich (bold, deeply colored surfaces) or neutral (gray surfaces; best when the accent is loud or a photo carries the color).
- Name the theme in two or three evocative words, e.g. "Night Web", "Plum Dusk", "Paper Mint".

## 2. Build it
- Call create_app_theme with name, dark, accent_color and tint. Leave bubble_colors and colors out: Dictator derives every surface, text, bubble and link color with perceptual (OKLCH) formulas and keeps text readable. Hand-picked colors are what makes themes look cheap; pass them only when the user names exact colors.
- Two-color ideas (e.g. red and blue): the accent is the color the user notices first; put the second color into bubble_colors only if it is the heart of the idea, as two shades, e.g. ["#C81E2A", "#2B4BC8"].
- wallpaper auto gives a matching four-color gradient. Use none for a clean flat look.

## 3. A picture as the background (optional, when asked or clearly part of the idea)
- generate_image needs an OpenAI API key; if it asks for one, ask the user once with request_secret as the error says.
- Image models refuse copyrighted characters, logos and brands. Describe the style instead of naming them: for "Spider-Man" ask for "a dark night city skyline, red and blue neon, delicate spider-web lines, cinematic, no characters, no text, no logos".
- Backgrounds sit behind chat bubbles, so ask for: landscape 3:2, calm and low-contrast, darker for dark themes and lighter for light ones, details kept to the edges, no text, no faces in the middle.
- Set it with set_app_appearance path (wallpaper_blur: true if it's busy), then call create_app_theme with wallpaper keep so the picture becomes part of the theme and its link.

## 4. Finish
- Colors from create_app_theme are already checked for readability, so don't take screenshots to verify them. Look at a screenshot (mcp__telegram__screenshot) only after setting a photo background, to make sure text stays readable on it; if it doesn't, set wallpaper_blur or use a calmer image.
- Reply in one or two sentences: the theme's name, its colors in words and the t.me/addtheme link.
