# BlueVault - Cloud File Storage on AWS S3

A small "Google Drive style" web app. Users sign in, then upload, preview, download, search and delete files that are stored in a **private Amazon S3 bucket**.

Built as a beginner-friendly AWS cloud project with Python, Flask and Boto3.

## Features

- Responsive sign-in page and dashboard (desktop and mobile), blue-and-white theme
- Dashboard with total files, storage used, space left, file types and recent uploads
- Upload up to 5 files at once (drag and drop or browse) with a progress bar
- File table with name, type, size and upload date
- Search files by name
- View (PDF, images, text), download and delete files
- Success and error notifications
- Security: hashed password, CSRF protection, login lockout, file type / size / content checks, private bucket, encryption at rest, expiring download links, least-privilege IAM

## Technology stack

| Layer | Tools |
|---|---|
| Frontend | HTML, CSS, JavaScript, Bootstrap 5, Bootstrap Icons |
| Backend | Python 3.10+, Flask, Boto3 |
| Cloud | Amazon S3, IAM, EC2 (optional), CloudWatch (optional) |
| Tools | Git, GitHub, VS Code |

## Architecture

```
 Browser  --HTTPS/HTTP-->  Flask app (EC2 or your laptop)  --Boto3-->  Amazon S3 (private bucket)
    ^                          |  login, validation, CSRF                  |
    |                          |                                           |
    +---- short-lived presigned URL (download / view) <--------------------+
```

1. The user signs in. The password is checked against a hash (never stored as plain text).
2. Uploads go from the browser to Flask. Flask checks the file name, type, size and content, then saves it to S3 with encryption.
3. Files are listed with the S3 `ListObjectsV2` call.
4. For download or view, Flask asks S3 for a **presigned URL** that works for 5 minutes. The bucket stays private.
5. Flask talks to AWS using credentials from environment variables locally, or an **IAM role** on EC2. No keys are in the code.

## Project structure

```
cloud-file-storage/
    app.py               Flask routes, security, S3 logic
    config.py            Settings read from environment variables
    generate_hash.py     Creates the password hash for .env
    requirements.txt     Python packages
    .env.example         Template for your secrets (copy to .env)
    .gitignore           Keeps .env and keys out of Git
    README.md
    templates/
        login.html
        dashboard.html
    static/
        css/style.css
        js/script.js
    tests/
        test_app.py      Automated tests using a fake S3
    docs/screenshots/    Put your screenshots here
```

---

## Part 1 - AWS setup (step by step)

### 1.1 Create an AWS account
1. Go to https://aws.amazon.com and choose **Create an AWS Account**.
2. Enter email, password and account name, then add contact details.
3. Add a debit or credit card (AWS requires it, even for free usage) and verify your phone number.
4. Choose the free / basic support plan.
5. Sign in as the **root user**, open the account menu, then **Security credentials**, and turn on **MFA** (multi-factor authentication). Do this now.

> Never use the root user for daily work and never create access keys for it.

### 1.2 Open the console and set a billing alert
1. Sign in at https://console.aws.amazon.com.
2. Top-right, pick a region. This project uses **Asia Pacific (Mumbai) `ap-south-1`**.
3. Search for **Billing and Cost Management**, then **Budgets**, then **Create budget**. Choose a monthly cost budget with a small amount you are happy with and add your email for alerts.

### 1.3 Create the S3 bucket
1. Search for **S3** and click **Create bucket**.
2. **Bucket type:** General purpose.
3. **Bucket name:** must be globally unique, lowercase, e.g. `yourname-bluevault-2026`. Write it down.
4. **Region:** Asia Pacific (Mumbai) `ap-south-1`.
5. **Object Ownership:** ACLs disabled (recommended).
6. **Block Public Access settings:** keep **Block all public access = ON** (all four boxes ticked).
7. **Bucket Versioning:** Disable (keeps costs lower).
8. **Default encryption:** Server-side encryption with Amazon S3 managed keys (SSE-S3).
9. Click **Create bucket**.

### 1.4 Secure bucket permissions
The bucket is private by default, so no bucket policy is needed. Optionally, force encrypted connections: open the bucket, **Permissions**, **Bucket policy**, **Edit**, paste this (replace `YOUR-BUCKET-NAME`) and save:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "DenyInsecureTransport",
      "Effect": "Deny",
      "Principal": "*",
      "Action": "s3:*",
      "Resource": [
        "arn:aws:s3:::YOUR-BUCKET-NAME",
        "arn:aws:s3:::YOUR-BUCKET-NAME/*"
      ],
      "Condition": { "Bool": { "aws:SecureTransport": "false" } }
    }
  ]
}
```

### 1.5 Create a least-privilege IAM policy and user
**Policy**
1. Search for **IAM**, then **Policies**, then **Create policy**, then the **JSON** tab.
2. Paste this (replace `YOUR-BUCKET-NAME` in both places):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ListAppFolders",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::YOUR-BUCKET-NAME",
      "Condition": { "StringLike": { "s3:prefix": ["users/*"] } }
    },
    {
      "Sid": "ManageAppObjects",
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::YOUR-BUCKET-NAME/users/*"
    }
  ]
}
```
3. Name it `BlueVaultS3Access` and create it.

**User (for running on your own computer)**
1. IAM, **Users**, **Create user**. Name: `bluevault-app`. Do **not** tick console access.
2. **Attach policies directly**, then select `BlueVaultS3Access`. Create the user.
3. Open the user, **Security credentials**, **Create access key**, choose **Application running outside AWS**, and create it.
4. Copy the **Access key ID** and **Secret access key** now (the secret is shown only once).

### 1.6 Keep credentials secure
- Put them only in your local `.env` file (it is in `.gitignore`).
- Never paste them in code, chat, screenshots or GitHub.
- If a key leaks: IAM, user, Security credentials, **Deactivate** and delete it, then create a new one.
- On EC2, use an IAM role instead of keys (see Part 5).

### 1.7 How Flask connects to S3
`config.py` loads `.env` into environment variables. Boto3 automatically reads `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` from the environment (or the EC2 role), so `app.py` simply calls `boto3.client("s3", region_name=...)`. Uploads use `upload_fileobj`, listing uses `list_objects_v2`, downloads use `generate_presigned_url`, and deletes use `delete_object`.

---

## Part 2 - Run it on your computer

Requirements: Python 3.10 or newer, Git, VS Code.

```bash
# 1. Open the project folder in a terminal (VS Code: Terminal > New Terminal)
cd cloud-file-storage

# 2. Create and activate a virtual environment
python -m venv venv
#   Windows PowerShell:   venv\Scripts\Activate.ps1
#   Windows CMD:          venv\Scripts\activate.bat
#   macOS / Linux:        source venv/bin/activate

# 3. Install packages
pip install -r requirements.txt

# 4. Create your settings file
#   Windows: copy .env.example .env      macOS/Linux: cp .env.example .env

# 5. Create a SECRET_KEY and paste it into .env
python -c "import secrets; print(secrets.token_hex(32))"

# 6. Create your password hash and paste the printed line into .env
python generate_hash.py

# 7. Edit .env: set S3_BUCKET_NAME, AWS_REGION, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY

# 8. Start the app
python app.py
```

Open http://127.0.0.1:5000 and sign in with `ADMIN_USERNAME` and the password you chose.

If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

---

## Part 3 - Testing every feature

### Automatic tests (no AWS needed)
```bash
pip install pytest moto
python -m pytest -v
```
These use a fake S3 and check login, upload, download links, delete, blocked files, size limits and error handling.

### Manual tests (real AWS)

| Feature | What to do | Expected result |
|---|---|---|
| Login | Enter wrong password | Red "Incorrect username or password" message |
| Login | Enter correct details | Dashboard opens |
| Lockout | Fail 5 times | "Too many failed attempts" for 5 minutes |
| Upload | Upload > Choose a PDF > **Upload to S3** | Green toast; file appears in My files; also visible in the S3 console under `users/<username>/` |
| View files | Open **My files** and **Dashboard** | Name, type, size, date; totals update |
| Search | Type part of a file name in the top search box | Table filters instantly |
| View | Click the eye icon on a PDF or image | Opens in a new tab |
| Download | Click the download icon | Browser saves the file |
| Delete | Click the trash icon, then **Delete file** | Green toast; file gone from the table and from S3 |
| Invalid type | Try uploading an `.exe` | Red toast "not allowed" |
| Too large | Upload a file bigger than `MAX_UPLOAD_MB` | Red toast "larger than ... MB" |
| Fake file | Rename a text file to `photo.png` and upload | Red toast "does not look like a real .png" |
| AWS failure | Set a wrong `S3_BUCKET_NAME` in `.env`, restart, open the dashboard | Red toast "The S3 bucket ... does not exist" |
| Bad keys | Change `AWS_SECRET_ACCESS_KEY` to a wrong value, restart | Red toast about invalid credentials |
| Mobile | Press F12 in the browser, toggle device toolbar | Sidebar becomes a menu button; table stays readable |

Fix `.env` after the failure tests and restart the app.

---

## Part 4 - Cost guide (important)

AWS services are **not always free**. Free tier rules change, so read the current terms at https://aws.amazon.com/free before you start.

What can cost money:
- **S3:** storage per GB-month, requests (upload / list / download), and data transferred **out** to the internet.
- **EC2:** every hour the instance runs, plus its **EBS disk**, plus a **public IPv4 address** (charged hourly).
- **CloudWatch:** logs and custom metrics beyond the free allowance.

How to avoid surprises:
1. Create a **Budget** with email alerts (step 1.2).
2. Keep `STORAGE_QUOTA_MB` small and upload only small test files.
3. After a demo, **delete the files, then the bucket** (S3 > bucket > Empty > Delete).
4. **Terminate** (not just stop) the EC2 instance when finished. A stopped instance still pays for its disk.
5. Check **Billing > Bills** every few days.

---

## Part 5 - Deploy on AWS EC2 (optional)

Run the app locally first. Then:

### 5.1 Create an IAM role for the server (no keys needed)
1. IAM, **Roles**, **Create role**, trusted entity **AWS service**, use case **EC2**.
2. Attach `BlueVaultS3Access`. Name it `BlueVaultEC2Role`.

### 5.2 Launch the instance
1. EC2, **Launch instance**. Name: `bluevault`.
2. AMI: **Ubuntu Server 24.04 LTS**. Instance type: choose one marked **Free tier eligible** if shown (for example `t3.micro` or `t2.micro`).
3. Key pair: create one, download the `.pem` file, keep it private.
4. **Security group** (firewall) inbound rules:

| Type | Port | Source | Why |
|---|---|---|---|
| SSH | 22 | **My IP** | Only you can log in |
| HTTP | 80 | Anywhere (0.0.0.0/0) | Web access |

Do not open port 5000 or 8000 to the world.
5. **Advanced details > IAM instance profile:** `BlueVaultEC2Role`.
6. Launch.

### 5.3 Install and configure
```bash
ssh -i your-key.pem ubuntu@<EC2-PUBLIC-IP>

sudo apt update && sudo apt install -y python3-venv python3-pip nginx git
git clone https://github.com/<your-username>/cloud-file-storage.git
cd cloud-file-storage
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
nano .env
```
In `.env` on the server: set `SECRET_KEY`, `ADMIN_USERNAME`, `ADMIN_PASSWORD_HASH`, `S3_BUCKET_NAME`, `AWS_REGION`, and `TRUST_PROXY=true`. **Delete the two AWS key lines**; the IAM role supplies credentials. Keep `SESSION_COOKIE_SECURE=false` while using plain HTTP. If you add HTTPS (domain + Certbot), set it to `true`.

Test: `python app.py` should start without errors (press Ctrl+C to stop).

### 5.4 Run with Gunicorn as a service
```bash
sudo nano /etc/systemd/system/bluevault.service
```
```ini
[Unit]
Description=BlueVault Flask app
After=network.target

[Service]
User=ubuntu
WorkingDirectory=/home/ubuntu/cloud-file-storage
ExecStart=/home/ubuntu/cloud-file-storage/venv/bin/gunicorn -w 2 -b 127.0.0.1:8000 app:app
Restart=always

[Install]
WantedBy=multi-user.target
```
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now bluevault
sudo systemctl status bluevault
```

### 5.5 Nginx in front
```bash
sudo nano /etc/nginx/sites-available/bluevault
```
```nginx
server {
    listen 80;
    server_name _;
    client_max_body_size 55M;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```
```bash
sudo ln -s /etc/nginx/sites-available/bluevault /etc/nginx/sites-enabled/
sudo rm /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl restart nginx
```
Open `http://<EC2-PUBLIC-IP>`. View logs with `sudo journalctl -u bluevault -f`.

### 5.6 CloudWatch (optional)
Attach the AWS-managed policy `CloudWatchAgentServerPolicy` to the role, install the CloudWatch agent, and ship `/var/log/nginx/*.log` and the journal. Remember logs can add cost.

---

## Part 6 - Upload to GitHub

1. On https://github.com click **New repository**. Name: `cloud-file-storage`. Public. Do **not** add a README (you already have one). Click **Create**.
2. In your project folder:

```bash
git init
git add .
git status                      # check that .env is NOT listed
git commit -m "Initial commit: cloud file storage app on AWS S3"
git branch -M main
git remote add origin https://github.com/<your-username>/cloud-file-storage.git
git push -u origin main
```
If Git asks who you are: `git config --global user.name "Your Name"` and `git config --global user.email "you@example.com"`. For the password prompt, use a GitHub **Personal Access Token** (Settings > Developer settings).

3. Take screenshots (login, dashboard, files, upload, S3 console showing your file) and save them in `docs/screenshots/`. Then add them below and push again:
```bash
git add docs/screenshots
git commit -m "Add screenshots"
git push
```

## Screenshots

| Login | Dashboard |
|---|---|
| ![Login](docs/screenshots/login.png) | ![Dashboard](docs/screenshots/dashboard.png) |

| My files | S3 bucket |
|---|---|
| ![Files](docs/screenshots/files.png) | ![S3](docs/screenshots/s3-bucket.png) |

## Troubleshooting

| Problem | Fix |
|---|---|
| `Missing settings: ...` on start | Fill in `.env` (copy from `.env.example`) |
| "AWS credentials were not found" | Check the two AWS key lines in `.env`, or the EC2 role |
| "AWS refused the request" | IAM policy bucket name is wrong, or policy not attached |
| "bucket does not exist" | `S3_BUCKET_NAME` typo, or wrong `AWS_REGION` |
| Login always fails | Re-run `generate_hash.py`; keep the hash in single quotes in `.env` |
| Large upload fails | Check `MAX_UPLOAD_MB` and, on EC2, Nginx `client_max_body_size` |

## Future enhancements

- Multiple users with registration and a database (SQLite / Amazon RDS)
- Folders, rename and move
- Share links with custom expiry
- Direct browser-to-S3 uploads with presigned POST for very large files
- Virus scanning with Lambda, S3 event notifications
- HTTPS with a domain, Route 53 and Certbot
- Docker image and CI/CD with GitHub Actions
- Infrastructure as code with Terraform or CloudFormation

## License

MIT - free to use for learning and portfolio projects.
