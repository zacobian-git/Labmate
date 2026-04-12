# 🚀 Quick Deploy to Render.com

This guide will get your LABMATE application deployed to Render in under 15 minutes.

## Prerequisites

- Git repository (GitHub, GitLab, or Bitbucket)
- Render.com account (free tier available)

## Step-by-Step Deployment

### 1️⃣ Prepare Your Code

```bash
# Ensure all changes are committed
git add .
git commit -m "Ready for production deployment"
git push origin main
```

### 2️⃣ Create Render Account

1. Go to https://render.com
2. Sign up with GitHub/GitLab
3. Authorize Render to access your repositories

### 3️⃣ Create PostgreSQL Database

1. Click **"New +"** → **"PostgreSQL"**
2. Fill in:
   - **Name**: `labmate-db`
   - **Database**: `labmate_production`
   - **User**: `labmate_user`
   - **Region**: Choose closest to your users (e.g., Oregon)
   - **PostgreSQL Version**: 16 (latest)
   - **Plan**: Free
3. Click **"Create Database"**
4. Wait 2-3 minutes for database to be ready
5. **IMPORTANT**: Copy the **"Internal Database URL"** (starts with `postgresql://`)

### 4️⃣ Create Web Service

1. Click **"New +"** → **"Web Service"**
2. Connect your Git repository
3. Select your repository from the list
4. Configure the service:

   **Basic Settings:**
   - **Name**: `labmate-web` (or your preferred name)
   - **Region**: Same as database (e.g., Oregon)
   - **Branch**: `main`
   - **Root Directory**: Leave empty
   - **Runtime**: Python 3

   **Build & Deploy:**
   - **Build Command**: `./build.sh`
   - **Start Command**: `gunicorn --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 120 wsgi:app`

   **Plan:**
   - Select **Free** (or paid for better performance)

5. Click **"Advanced"** to add environment variables

### 5️⃣ Configure Environment Variables

Click **"Add Environment Variable"** for each:

#### Required Variables:

| Key | Value | Notes |
|-----|-------|-------|
| `SECRET_KEY` | Generate one* | Must be 64+ characters |
| `DATABASE_URL` | Paste from step 3 | Internal Database URL |
| `FLASK_ENV` | `production` | Enables production mode |
| `SESSION_COOKIE_SECURE` | `true` | Enforces HTTPS cookies |

*To generate SECRET_KEY:
```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

#### Optional (Email Notifications):

| Key | Value |
|-----|-------|
| `MAIL_SERVER` | `smtp.resend.com` |
| `MAIL_PORT` | `587` |
| `MAIL_USE_TLS` | `true` |
| `MAIL_USERNAME` | `resend` |
| `MAIL_PASSWORD` | Your Resend API key |
| `MAIL_DEFAULT_SENDER` | `noreply@yourdomain.com` |

### 6️⃣ Deploy!

1. Click **"Create Web Service"**
2. Render will:
   - Clone your repository
   - Run `build.sh` (install dependencies + migrations)
   - Start the application with Gunicorn
3. Wait 5-10 minutes for first deployment
4. Watch the logs for any errors

### 7️⃣ Access Your Application

1. Once deployed, you'll see a URL like: `https://labmate-web.onrender.com`
2. Click the URL to open your application
3. You should see the login page

### 8️⃣ Initial Setup (CRITICAL!)

#### Change Default Admin Password

1. Login with default credentials:
   - **Email**: `admin@example.com`
   - **Password**: `ChangeMe123!`
2. Go to **Profile** (top right)
3. **Immediately change** your email and password
4. Click **"Update Profile"**

#### Configure System Settings

1. Go to **Settings** → **System Settings**
2. Update:
   - Organization name
   - Upload logo (optional)
   - Shipping/billing addresses
   - Terms and conditions
3. Click **"Save Settings"**

#### Add Initial Data

1. **Categories**: Go to Inventory → Categories → Add Category
   - Add: Chemicals, Glassware, Instruments, Consumables, Safety
2. **Vendors**: Go to Purchasing → Vendors → Add Vendor
   - Add your suppliers with contact info
3. **Users**: Go to Admin → User Management → Add User
   - Create accounts for your team

### 9️⃣ Verify Everything Works

Test these features:
- ✅ Login with new credentials
- ✅ Add an inventory item
- ✅ Create a purchase order
- ✅ Upload a profile picture
- ✅ Generate a report
- ✅ Check notifications bell

## 🎉 You're Live!

Your LABMATE application is now running in production on Render!

## Important Notes

### ⚠️ Free Tier Limitations

- **Sleeps after 15 minutes** of inactivity (first request after sleep takes ~30 seconds)
- **512 MB RAM** limit
- **Ephemeral storage** - uploaded files are lost on restart/redeploy
- **90-day data retention** for database backups

### 💡 Recommendations for Production Use

1. **Upgrade to Starter Plan** ($7/month each for web + database):
   - No sleeping
   - Better performance
   - Persistent disk available
   - Automatic backups

2. **Use External Storage** for file uploads:
   - AWS S3
   - Cloudinary
   - Backblaze B2

3. **Set Up Monitoring**:
   - UptimeRobot (free uptime monitoring)
   - Sentry (error tracking)
   - Render metrics dashboard

## Troubleshooting

### Build Fails

**Check logs in Render dashboard:**
```
Common issues:
- Missing dependencies → Update requirements.txt
- Python version mismatch → Check runtime.txt
- build.sh not executable → Render handles this automatically
```

### Application Won't Start

**Check environment variables:**
- Verify `SECRET_KEY` is set
- Verify `DATABASE_URL` is correct
- Verify `FLASK_ENV=production`

**Check logs for errors:**
- Go to Render dashboard → Your service → Logs
- Look for Python tracebacks

### Database Connection Errors

**Verify:**
- Database is in same region as web service
- `DATABASE_URL` is the **Internal** URL (not External)
- Database is running (check database dashboard)

### Can't Login

**Reset admin password:**
```bash
# Connect to your database via Render shell
# Run these SQL commands:
UPDATE user SET password_hash = '<new_hash>' WHERE email = 'admin@example.com';
```

Or redeploy with fresh database.

### Files Not Persisting

**This is expected on free tier:**
- Render free tier has ephemeral storage
- Files are lost on restart/redeploy
- Solutions:
  1. Upgrade to paid plan with persistent disk
  2. Use external storage (S3, Cloudinary)
  3. Accept limitation for non-critical files

## Updating Your Application

### Deploy New Changes

```bash
# Make your changes
git add .
git commit -m "Update feature X"
git push origin main

# Render automatically detects and deploys
```

### Manual Deploy

1. Go to Render dashboard
2. Select your web service
3. Click **"Manual Deploy"**
4. Select branch
5. Click **"Deploy"**

### Rollback

If something breaks:
1. Go to Render dashboard
2. Select your web service
3. Click **"Rollback"** to previous version

## Security Checklist

- ✅ Changed default admin password
- ✅ `SECRET_KEY` is random and secure
- ✅ `SESSION_COOKIE_SECURE=true` is set
- ✅ HTTPS is enforced (automatic on Render)
- ✅ `.env` file is not committed to Git
- ✅ All environment variables are set in Render dashboard
- ✅ Database is not publicly accessible
- ✅ Regular backups are configured

## Getting Help

- **Render Docs**: https://render.com/docs
- **Render Community**: https://community.render.com
- **Application Logs**: Render Dashboard → Your Service → Logs
- **Database Logs**: Render Dashboard → Your Database → Logs

## Next Steps

1. ✅ Train your team on the system
2. ✅ Import existing inventory data
3. ✅ Set up regular data exports
4. ✅ Configure email notifications
5. ✅ Create user documentation
6. ✅ Set up uptime monitoring
7. ✅ Plan backup strategy

## Cost Breakdown

### Free Tier (Current)
- Web Service: $0/month
- PostgreSQL: $0/month
- **Total: $0/month**

### Recommended Production
- Web Service (Starter): $7/month
- PostgreSQL (Starter): $7/month
- **Total: $14/month**

### High Traffic
- Web Service (Standard): $25/month
- PostgreSQL (Standard): $25/month
- **Total: $50/month**

---

**Need more help?** Check `docs/PRODUCTION_DEPLOYMENT_CHECKLIST.md` for detailed information.

**Last Updated**: April 11, 2026
