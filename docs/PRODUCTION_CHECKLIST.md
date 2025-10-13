# Production Deployment Checklist

Use this checklist to ensure your NLIMS-WEB application is production-ready.

## Pre-Deployment

### Code Preparation
- [x] All code committed to Git repository
- [x] `.gitignore` configured properly
- [x] No sensitive data in repository
- [x] Dependencies listed in `requirements.txt`
- [x] Configuration separated (config.py)
- [x] Error handlers implemented
- [x] Logging configured
- [x] Health check endpoint added

### Security
- [x] CSRF protection enabled (Flask-WTF)
- [x] Password hashing implemented
- [x] SQL injection prevention (SQLAlchemy ORM)
- [x] File upload validation
- [x] Secure session configuration
- [ ] SECRET_KEY generated (do this during deployment)
- [ ] Default admin password will be changed after first login

### Database
- [x] Database models defined
- [x] Migrations configured (Flask-Migrate)
- [x] Database initialization script ready
- [ ] PostgreSQL database created on Render
- [ ] DATABASE_URL configured

### Files & Directories
- [x] Upload directories created
- [x] `.gitkeep` files for empty directories
- [x] Static files organized
- [x] Templates organized
- [x] Error templates created

## Deployment Steps

### 1. Repository Setup
- [ ] Code pushed to GitHub/GitLab/Bitbucket
- [ ] Repository is accessible
- [ ] Main branch is up to date

### 2. Render.com Setup
- [ ] Render account created
- [ ] PostgreSQL database created
- [ ] Database connection string copied
- [ ] Web service created
- [ ] Repository connected

### 3. Environment Variables
Configure these in Render dashboard:

#### Required
- [ ] `SECRET_KEY` - Generate with: `python -c "import secrets; print(secrets.token_hex(32))"`
- [ ] `DATABASE_URL` - From Render PostgreSQL (Internal URL)
- [ ] `FLASK_ENV` - Set to `production`

#### Optional (Email)
- [ ] `MAIL_SERVER`
- [ ] `MAIL_PORT`
- [ ] `MAIL_USE_TLS`
- [ ] `MAIL_USERNAME`
- [ ] `MAIL_PASSWORD`
- [ ] `MAIL_DEFAULT_SENDER`

### 4. Build Configuration
- [ ] Build command: `./build.sh`
- [ ] Start command: `gunicorn app:app`
- [ ] Python version: 3.11.0
- [ ] Region selected

### 5. Deploy
- [ ] Manual deploy triggered
- [ ] Build logs reviewed
- [ ] No errors in build
- [ ] Application started successfully

## Post-Deployment

### Initial Configuration
- [ ] Application URL accessible
- [ ] Login page loads correctly
- [ ] Logged in with default credentials (admin@example.com / admin123)
- [ ] **CRITICAL: Changed admin password immediately**
- [ ] Updated admin email address
- [ ] Created additional admin user (backup)

### System Settings
- [ ] Organization name configured
- [ ] Organization logo uploaded (optional)
- [ ] Shipping address configured
- [ ] Billing address configured
- [ ] Terms and conditions added
- [ ] Email settings tested (if configured)

### Initial Data
- [ ] Default categories verified
- [ ] Additional categories added (if needed)
- [ ] First vendor added
- [ ] First project added (if applicable)
- [ ] Test inventory item added

### Testing
- [ ] User login/logout works
- [ ] User roles work correctly
- [ ] Inventory CRUD operations work
- [ ] Category management works
- [ ] Vendor management works
- [ ] Purchase order creation works
- [ ] Bill upload works
- [ ] Reports generate correctly
- [ ] File uploads work
- [ ] Email notifications work (if configured)
- [ ] Search functionality works
- [ ] Export functionality works
- [ ] Import functionality works

### Performance & Monitoring
- [ ] Application responds quickly
- [ ] No errors in logs
- [ ] Health check endpoint works (`/health`)
- [ ] Database queries are efficient
- [ ] File uploads complete successfully

### Security Verification
- [ ] HTTPS is enforced (automatic on Render)
- [ ] Default credentials changed
- [ ] No sensitive data exposed in logs
- [ ] Error pages don't reveal system info
- [ ] File upload restrictions work
- [ ] CSRF protection working
- [ ] Session management working

### Documentation
- [ ] User documentation prepared
- [ ] Admin documentation prepared
- [ ] Deployment documentation reviewed
- [ ] Security policy reviewed
- [ ] Backup procedures documented

## Ongoing Maintenance

### Daily
- [ ] Monitor application logs
- [ ] Check for errors
- [ ] Verify application is accessible

### Weekly
- [ ] Review user activity
- [ ] Check disk space usage
- [ ] Review uploaded files
- [ ] Check database size

### Monthly
- [ ] Update dependencies (if needed)
- [ ] Review and rotate credentials
- [ ] Audit user accounts
- [ ] Review security logs
- [ ] Test backup restoration
- [ ] Review and update documentation

### Quarterly
- [ ] Security audit
- [ ] Performance review
- [ ] User feedback review
- [ ] Feature planning

## Troubleshooting

### Application Won't Start
1. Check build logs in Render dashboard
2. Verify all environment variables are set
3. Check DATABASE_URL is correct
4. Verify Python version matches runtime.txt
5. Check for syntax errors in code

### Database Connection Errors
1. Verify DATABASE_URL is set correctly
2. Check database is running
3. Verify database is in same region
4. Check connection pool settings
5. Review database logs

### File Upload Issues
1. Check file size limits
2. Verify upload directories exist
3. Check file permissions
4. Review allowed file extensions
5. Check disk space

### Email Not Sending
1. Verify MAIL_* variables are set
2. Check SMTP credentials
3. Test SMTP connection
4. Review email provider settings
5. Check spam folders

### Performance Issues
1. Review database query performance
2. Check for N+1 queries
3. Monitor memory usage
4. Review log file sizes
5. Consider upgrading plan

## Rollback Procedure

If deployment fails:
1. Go to Render dashboard
2. Select web service
3. Click "Rollback" to previous version
4. Or manually deploy previous commit
5. Investigate issue before redeploying

## Support Contacts

- **System Administrator**: [Your contact]
- **IT Support**: [Your contact]
- **Render Support**: https://render.com/docs
- **Emergency Contact**: [Your contact]

## Notes

- Free tier limitations:
  - Application sleeps after 15 minutes of inactivity
  - 512MB RAM limit
  - Ephemeral storage (files lost on restart)
  
- For production use, consider:
  - Upgrading to paid plan ($7/month)
  - Using external file storage (S3)
  - Setting up monitoring alerts
  - Implementing automated backups

## Sign-off

- [ ] Deployment completed by: _________________ Date: _________
- [ ] Verified by: _________________ Date: _________
- [ ] Users notified: _________________ Date: _________
- [ ] Documentation updated: _________________ Date: _________

---

**Last Updated**: [Date]
**Version**: 1.0
**Status**: Production Ready ✅
