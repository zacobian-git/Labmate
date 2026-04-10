# Production Deployment Checklist for Render.com

## Pre-Deployment Security Checklist

### ✅ Environment Variables
- [ ] `SECRET_KEY` is set to a cryptographically secure random value (64+ chars)
- [ ] `DATABASE_URL` points to production PostgreSQL database
- [ ] `FLASK_ENV` is set to `production`
- [ ] `SESSION_COOKIE_SECURE` is set to `true`
- [ ] All `MAIL_*` variables are configured (if using email)
- [ ] No sensitive data in `.env` file (it should not be committed)

### ✅ Security Configuration
- [ ] `.env` is in `.gitignore`
- [ ] Default admin password has been changed
- [ ] All test/demo accounts have been removed
- [ ] CSRF protection is enabled (default: yes)
- [ ] Rate limiting is configured (default: 10/min on login)
- [ ] HTTPS is enforced (Render does this automatically)
- [ ] Security headers are enabled (X-Frame-Options, etc.)

### ✅ Database
- [ ] PostgreSQL database is created on Render
- [ ] Database is in the same region as web service
- [ ] Migrations are up to date (`flask db upgrade`)
- [ ] Database connection pooling is configured
- [ ] Backup strategy is in place

### ✅ Application Configuration
- [ ] `app.py` exports `app` variable (not `flask_app`)
- [ ] `build.sh` is executable (`chmod +x build.sh`)
- [ ] `requirements.txt` includes all dependencies
- [ ] `runtime.txt` specifies Python 3.11.0
- [ ] Health check endpoint `/health` is working

### ✅ File Uploads
- [ ] Understand that Render free tier has ephemeral storage
- [ ] Uploaded files will be lost on restart/redeploy
- [ ] Consider external storage (S3, Cloudinary) for production
- [ ] Or upgrade to paid plan with persistent disks

## Deployment Steps

### 1. Prepare Repository

```bash
# Ensure all changes are committed
git add .
git commit -m "Production deployment ready"
git push origin main
```

### 2. Create Render Account
1. Go to https://render.com
2. Sign up or log in
3. Connect your GitHub/GitLab account

### 3. Create PostgreSQL Database
1. Click "New +" → "PostgreSQL"
2. Name: `labmate-db`
3. Database: `labmate_production`
4. User: `labmate_user`
5. Region: Choose closest to your users
6. Plan: Free (or paid for better performance)
7. Click "Create Database"
8. **Copy the Internal Database URL** (you'll need this)

### 4. Create Web Service
1. Click "New +" → "Web Service"
2. Connect your Git repository
3. Configure:
   - **Name**: `labmate-web`
   - **Region**: Same as database
   - **Branch**: `main`
   - **Runtime**: Python 3
   - **Build Command**: `./build.sh`
   - **Start Command**: `gunicorn --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 120 app:app`
   - **Plan**: Free (or paid)

### 5. Configure Environment Variables

In the web service "Environment" tab, add:

**Required:**
```
SECRET_KEY=<generate with: python -c "import secrets; print(secrets.token_hex(32))">
DATABASE_URL=<paste Internal Database URL from step 3>
FLASK_ENV=production
SESSION_COOKIE_SECURE=true
```

**Optional (Email):**
```
MAIL_SERVER=smtp.resend.com
MAIL_PORT=587
MAIL_USE_TLS=true
MAIL_USE_SSL=false
MAIL_USERNAME=resend
MAIL_PASSWORD=<your-api-key>
MAIL_DEFAULT_SENDER=noreply@yourdomain.com
```

### 6. Deploy
1. Click "Create Web Service"
2. Wait 5-10 minutes for build
3. Check logs for errors
4. Visit the provided URL

### 7. Post-Deployment Setup

#### Change Default Admin Credentials
1. Visit your app URL
2. Login: `admin@example.com` / `ChangeMe123!`
3. Go to Profile → Change email and password
4. **CRITICAL**: Do this immediately!

#### Configure System Settings
1. Go to Admin → System Settings
2. Update:
   - Organization name and logo
   - Shipping/billing addresses
   - Terms and conditions
   - Notification preferences

#### Add Initial Data
1. Categories (Chemicals, Glassware, Instruments, etc.)
2. Vendors with contact information
3. Storage locations
4. Projects (if applicable)
5. Additional admin/staff users

## Post-Deployment Verification

### ✅ Functionality Tests
- [ ] Can log in with new admin credentials
- [ ] Can create new users
- [ ] Can add inventory items
- [ ] Can create purchase orders
- [ ] Can upload files (profile pics, bills)
- [ ] Can generate PDF reports
- [ ] Email notifications work (if configured)
- [ ] Low stock alerts appear
- [ ] Expiry reports show correct data

### ✅ Security Tests
- [ ] HTTPS is enforced (check URL bar)
- [ ] Cannot access admin pages as regular user
- [ ] CSRF tokens are present in forms
- [ ] Rate limiting works on login (try 11 failed logins)
- [ ] Session expires after 24 hours
- [ ] Cannot upload non-allowed file types

### ✅ Performance Tests
- [ ] Pages load in < 3 seconds
- [ ] Database queries are efficient
- [ ] No memory leaks (check Render metrics)
- [ ] Logs show no errors

## Monitoring and Maintenance

### Daily
- [ ] Check Render dashboard for errors
- [ ] Review application logs
- [ ] Monitor database size

### Weekly
- [ ] Review user activity
- [ ] Check for failed login attempts
- [ ] Verify backups (if on paid plan)

### Monthly
- [ ] Update dependencies (`pip list --outdated`)
- [ ] Review and rotate API keys
- [ ] Check for security updates
- [ ] Export data backup

## Troubleshooting

### Build Fails
```bash
# Check build logs in Render dashboard
# Common issues:
# - Missing dependencies in requirements.txt
# - build.sh not executable
# - Python version mismatch
```

### Database Connection Errors
```bash
# Verify DATABASE_URL is correct
# Check database is running
# Ensure same region as web service
```

### Application Won't Start
```bash
# Check logs for errors
# Verify all environment variables are set
# Ensure app.py exports 'app' variable
# Check gunicorn command is correct
```

### File Uploads Not Persisting
```
# Render free tier has ephemeral storage
# Files are lost on restart/redeploy
# Solutions:
# 1. Upgrade to paid plan with persistent disk
# 2. Use external storage (S3, Cloudinary)
# 3. Accept limitation for non-critical files
```

## Rollback Procedure

If deployment has critical issues:

1. Go to Render dashboard
2. Select your web service
3. Click "Manual Deploy"
4. Select previous commit
5. Or click "Rollback" if available

## Scaling Recommendations

### Current Setup (Free Tier)
- 512 MB RAM
- Shared CPU
- Sleeps after 15 min inactivity
- 90 day data retention

### Recommended for Production (Starter Plan - $7/month each)
- 512 MB RAM (web)
- Dedicated CPU
- No sleeping
- Persistent disk available
- Better database performance

### For High Traffic (Standard Plan - $25/month each)
- 2 GB RAM
- More CPU
- Auto-scaling
- Advanced metrics

## Security Hardening (Optional)

### Additional Security Measures
1. **Enable 2FA** for Render account
2. **IP Whitelisting** for admin panel (requires custom code)
3. **Audit Logging** for sensitive operations
4. **Regular Security Scans** with tools like Safety
5. **Dependency Updates** with Dependabot

### Compliance Considerations
- **GDPR**: Add privacy policy, data export/deletion
- **HIPAA**: Requires BAA with Render (paid plans)
- **SOC 2**: Document security controls

## Support Resources

- **Render Docs**: https://render.com/docs
- **Flask Docs**: https://flask.palletsprojects.com/
- **Application Logs**: Render Dashboard → Your Service → Logs
- **Database Logs**: Render Dashboard → Your Database → Logs

## Emergency Contacts

- **Render Support**: support@render.com (paid plans)
- **Render Status**: https://status.render.com
- **Community**: https://community.render.com

## Success Criteria

Your deployment is successful when:
- ✅ Application is accessible via HTTPS
- ✅ Default admin password has been changed
- ✅ All core features work correctly
- ✅ No errors in logs
- ✅ Database is connected and migrations applied
- ✅ Security headers are present
- ✅ CSRF protection is working
- ✅ Rate limiting is active
- ✅ Users can be created and managed
- ✅ Inventory can be added and tracked

## Next Steps After Deployment

1. **User Training**: Train staff on the system
2. **Data Migration**: Import existing inventory data
3. **Backup Strategy**: Set up regular exports
4. **Monitoring**: Set up uptime monitoring (UptimeRobot, etc.)
5. **Documentation**: Create user guides
6. **Support Plan**: Define support procedures

---

**Last Updated**: 2026-04-11
**Version**: 1.0
**Deployment Target**: Render.com
