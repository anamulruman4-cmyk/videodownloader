TELEGRAM R2 VIDEO BOT — RENDER WEB SERVICE
==========================================

এই প্রজেক্টটি Docker-based Render Web Service-এর জন্য বানানো।
এতে একই container-এর মধ্যে:
1) Official Telegram Local Bot API Server
2) Python bot
চলে। Bot API local mode-এ 2,000 MB পর্যন্ত Telegram-এ upload করা যায়।
2 GB-এর বেশি (সর্বোচ্চ default 4 GB) ভিডিও R2-তে multipart upload হবে এবং R2 link পাঠাবে।

গুরুত্বপূর্ণ সীমা
----------------
- Local Telegram Bot API server: Telegram-এ সর্বোচ্চ 2,000 MB upload। 2 GB-এর বেশি Telegram video হিসেবে পাঠানো যাবে না।
- 2 GB-এর বেশি ভিডিও R2-তে থাকবে; bot link দেবে।
- 4 GB ভিডিও Telegram-এ admin-এর Telegram account থেকে পাঠাতে হলে Telegram-এর নিজস্ব client upload allowance এবং Render-এর RAM/disk/time সীমা প্রযোজ্য।
- Render-এর Persistent Disk paid service-এ লাগে। render.yaml-এ Starter + 10 GB disk দেওয়া আছে; 4 GB ফাইল প্রসেস করতে পর্যাপ্ত disk free রাখতে হবে।
- Render free plan-এ এই multi-GB workload নির্ভরযোগ্যভাবে চালানো যাবে না।
- R2 storage/egress/operations free allowance-এর বেশি হলে Cloudflare charge হতে পারে।
- R2 private bucket হলে share link 7 দিন পর expire হবে। স্থায়ী link চাইলে R2 bucket-এ custom domain/public access configure করে R2_PUBLIC_BASE_URL সেট করো। Public link যে কেউ খুলতে পারবে।

ফাইল
----
bot.py             মূল bot
Dockerfile         Local Bot API + Python bot build
entrypoint.sh      container startup
render.yaml        Render Web Service config
requirements.txt   Python dependencies
.env.example       Environment variable template

ধাপ ১ — Telegram API ID/HASH
-----------------------------
1. https://my.telegram.org এ login করো।
2. API development tools থেকে api_id এবং api_hash নাও।
3. এগুলো Render Environment-এ TELEGRAM_API_ID এবং TELEGRAM_API_HASH নামে বসাও।

ধাপ ২ — Bot Token
-----------------
BotFather থেকে token নিয়ে Render Environment-এ BOT_TOKEN বসাও।
কখনো GitHub-এ token commit করবে না।

ADMIN_IDS=0 এখন placeholder হিসেবে রাখা আছে।
বটের admin হিসেবে নিজের numeric Telegram user ID বসাতে হবে:
ADMIN_IDS=123456789
0 থাকলে কেউ admin হিসেবে অনুমোদিত হবে না।

ধাপ ৩ — Cloudflare R2
---------------------
Cloudflare Dashboard > R2 > Manage R2 API Tokens থেকে Object Read & Write permission-সহ token তৈরি করো।
তারপর Render Environment-এ বসাও:
R2_ACCOUNT_ID
R2_ACCESS_KEY_ID
R2_SECRET_ACCESS_KEY
R2_BUCKET_NAME=videodownloader
R2_ENDPOINT=https://ACCOUNT_ID.r2.cloudflarestorage.com

Secret key কখনো কাউকে পাঠাবে না। আগে কোথাও প্রকাশ করে থাকলে token revoke করে নতুন token বানাও।

ধাপ ৪ — Render Web Service
--------------------------
1. ZIP extract করে GitHub repository-তে upload/push করো।
2. Render > New > Web Service > Connect repository।
3. Runtime Docker select করো; Dockerfile root folder-এ আছে।
4. Environment variables উপরের মতো সেট করো।
5. Persistent Disk mount path অবশ্যই /data, size কমপক্ষে 10 GB।
6. Deploy করো।
7. Render service URL খুলে /healthz দেখো; OK লেখা আসবে।

render.yaml Blueprint ব্যবহার করলে Starter plan এবং 10 GB disk প্রস্তাবিত থাকবে।
তোমার Render account-এ plan/disk pricing/availability দেখে confirm করো।

ধাপ ৫ — Telegram bot Local API-তে migrate
-----------------------------------------
যদি bot আগে api.telegram.org Cloud Bot API দিয়ে চালু করে থাকো, নতুন local server-এ চালানোর আগে একবার Cloud API-তে logOut করতে হবে।
একবারই চালাও:
https://api.telegram.org/botYOUR_BOT_TOKEN/logOut

Browser-এ {"ok":true,"result":true} এলে তারপর Render deploy/restart করো।
সতর্কতা: logOut করার পর Cloud Bot API-তে এই bot দিয়ে getUpdates চালাবে না। Local Bot API server-ই ব্যবহার করবে।
নতুন bot token হলে সাধারণত আগে Cloud API polling না চালিয়ে সরাসরি local mode deploy করা যায়।

ব্যবহার
------
/start   শুরু
/help    নির্দেশনা
/admin   admin status
/videos  সর্বশেষ 20টি ভিডিওর share link
/stats   admin storage stats
/delete VIDEO_ID  R2 থেকে ভিডিও delete (admin only)

Admin:
1. Bot-এ video হিসেবে অথবা MP4/MKV/MOV/WEBM document হিসেবে ভিডিও পাঠাও।
2. Bot Local Bot API থেকে ফাইল নিয়ে R2 multipart upload করবে।
3. 2,000,000,000 bytes পর্যন্ত Telegram-এ sendVideo চেষ্টা করবে।
4. এর বেশি হলে Telegram video পাঠাবে না; R2 share link দেবে।
5. আপলোড সফল হওয়ার ৩০ মিনিট পর R2 object এবং bot-এর পাঠানো Telegram video message স্বয়ংক্রিয়ভাবে delete করার চেষ্টা করবে।

নোট
---
- Telegram Bot API Local Server-এর local file mode ব্যবহৃত হচ্ছে; bot এবং Local Bot API একই container-এ চলে।
- একই Render service-এ একাধিক instance/scale করো না; attached persistent disk এক instance-এ ব্যবহারের জন্য।
- প্রতিটি ভিডিও আপলোড সফল হওয়ার ৩০ মিনিট পর R2 থেকে মুছে যাবে। Bot-এর পাঠানো Telegram video message থাকলে সেটিও delete করার চেষ্টা করবে; Telegram-এর delete policy/permissions-এর কারণে message delete ব্যর্থ হলেও R2 object delete করা হবে।
- SQLite DB এবং Telegram API data /data-তে থাকে; disk delete করলে DB/data হারাবে।
- বড় ভিডিও আপলোডের সময় service restart বা disk full হলে upload fail হতে পারে।
- R2 multipart transfer retry করে, কিন্তু interrupted upload সব ক্ষেত্রে resumable job হিসেবে continue হয় না; ব্যর্থ হলে আবার upload করতে হবে।
- 2GB সীমা বাইট হিসেবে 2,000,000,000 ধরা হয়েছে।
\n\nURL DOWNLOAD LIMITS\n-------------------\n- শুধু public YouTube, Facebook এবং TikTok URL allowlist করা হয়েছে।\n- Login/age/region restricted, private, DRM-protected বা সাইটের anti-bot বাধা থাকলে ডাউনলোড ব্যর্থ হতে পারে।\n- Platform পরিবর্তনের কারণে yt-dlp extractor মাঝে মাঝে update লাগতে পারে।\n- ব্যবহারকারীদের URL downloader-এ abuse/overload ঠেকাতে production-এ rate limit/queue যোগ করা উচিত।\n