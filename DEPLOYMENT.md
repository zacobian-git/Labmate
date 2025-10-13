# Deployment Guide for Render.com

This guide will help you deploy NLIMS-WEB (LABMATE) to Render.com.

## Prerequisites

1. A Render.com account (free tier available)
2. Git repository with your code (GitHub, GitLab, or Bitbucket)
3. Basic understanding of environment variables

## Deployment Steps

### 1. Prepare Your Repository

Ensure all the following files are in your repository:
- `app.py` - Main application file
- `config.py` - Configuration settings
- `requirements.txt` - Python dependencies
- `Procfile` - Process file for Render
- `build.sh` - Build script
- `runtime.txt` - Python version specification
- `render.yaml` - Render configuration (optional)

### 2. Push to Git Repository

```bash
git add .
git commit -m "Prepare for Render deployment"
git push origin main
```

### 3. Create a New Web Service on Render

1. Log in to [Render.com](https://render.com)
2. Click "New +" and select "Web Service"
3. Connect your Git repository
4. Configure the service:
   - **Name**: nlims-web (or your preferred name)
   - **Region**: Choose closest to your users
   - **Branch**: main
   - **Runtime**: Python 3
   - **Build Command**: `./build.sh`
   - **Start Command**: `gunicorn app:app`
   - **Plan**: Free (or paid for better performance)

### 4. Create PostgreSQL Database

1. From Render dashboard, click "New +" and select "PostgreSQL"
2. Configure:
   - **Name**: nlims-db
   - **Database**: nlims_production
   - **User**: nlims_user
   - **Region**: Same as web service
   - **Plan**: Free (or paid)
3. Click "Create Database"
4. Copy the "Internal Database URL" from the database info page

### 5. Configure Environment Variables

In your web service settings, add these environment variables:

#### Required Variables:
- `SECRET_KEY`: Generate a strong random key (use: `python -c "import secrets; print(secrets.token_hex(32))"`)
- `DATABASE_URL`: Paste the Internal Database URL from step 4
- `FLASK_ENV`: Set to `production`

#### Optional Email Variables (for notifications):
- `MAIL_SERVER`: Your SMTP server (e.g., smtp.mailersend.net)
- `MAIL_PORT`: SMTP port (usually 587)
- `MAIL_USE_TLS`: Set to `True`
- `MAIL_USERNAME`: Your email username
- `MAIL_PASSWORD`: Your email password
- `MAIL_DEFAULT_SENDER`: Default sender email address

### 6. Deploy

1. Click "Create Web Service" or "Manual Deploy"
2. Wait for the build to complete (5-10 minutes)
3. Once deployed, click on the URL to access your application

### 7. Initial Setup

1. Visit your deployed application URL
2. Log in with default credentials:
   - **Email**: admin@example.com
   - **Password**: admin123
3. **IMPORTANT**: Immediately change the admin password!
4. Go to System Settings and configure:
   - Organization details
   - Email settings
   - Shipping/billing information

## Post-Deployment Configuration

### Update Admin Credentials

1. Log in as admin
2. Go to Profile
3. Update email and password
4. Consider creating additional admin users

### Configure System Settings

1. Navigate to Admin → System Settings
2. Update:
   - Organization name and logo
   - Shipping and billing addresses
   - Terms and conditions
   - Notification preferences

### Add Initial Data

1. Add Categories (Chemicals, Glassware, etc.)
2. Add Vendors with contact information
3. Add Projects if applicable
4. Add initial inventory items

## Monitoring and Maintenance

### View Logs

1. Go to your Render dashboard
2. Select your web service
3. Click on "Logs" tab
4. Monitor for errors or issues

### Database Backups

Render automatically backs up PostgreSQL databases on paid plans. For free tier:
1. Regularly export data from the application
2. Consider upgrading to a paid plan for automatic backups

### Updates and Migrations

When you push updates to your repository:
1. Render automatically detects changes
2. Runs build script
3. Applies database migrations
4. Restarts the service

To manually trigger deployment:
1. Go to your web service dashboard
2. Click "Manual Deploy"
3. Select the branch to deploy

## Troubleshooting

### Application Won't Start

1. Check logs for error messages
2. Verify all environment variables are set correctly
3. Ensure DATABASE_URL is correct
4. Check that build.sh has execute permissions

### Database Connection Errors

1. Verify DATABASE_URL is set correctly
2. Ensure database is in the same region as web service
3. Check database is running and accessible
4. Review connection pool settings in config.py

### File Upload Issues

1. Render's free tier has ephemeral storage
2. Uploaded files are lost on restart
3. Consider using external storage (AWS S3, Cloudinary) for production
4. Or upgrade to a paid plan with persistent disks

### Email Not Sending

1. Verify all MAIL_* environment variables are set
2. Check SMTP credentials are correct
3. Ensure MAIL_USE_TLS is set to True
4. Check email provider allows SMTP access

## Security Best Practices

1. **Change Default Credentials**: Never use default admin credentials in production
2. **Use Strong SECRET_KEY**: Generate a cryptographically secure random key
3. **Enable HTTPS**: Render provides free SSL certificates
4. **Regular Updates**: Keep dependencies updated
5. **Monitor Logs**: Regularly check for suspicious activity
6. **Backup Data**: Regularly export important data
7. **Limit Access**: Use role-based access control
8. **Secure Email**: Use environment variables, never commit credentials

## Performance Optimization

### For Free Tier:
- Application may sleep after 15 minutes of inactivity
- First request after sleep takes longer (cold start)
- Limited to 512MB RAM

### To Improve Performance:
1. Upgrade to paid plan for:
   - No sleeping
   - More RAM and CPU
   - Faster response times
2. Optimize database queries
3. Add caching where appropriate
4. Minimize external API calls

## Scaling Considerations

As your usage grows:
1. **Upgrade Database**: Move to larger PostgreSQL plan
2. **Upgrade Web Service**: Increase RAM and CPU
3. **Add Redis**: For session storage and caching
4. **Use CDN**: For static files
5. **External Storage**: For file uploads (S3, etc.)
6. **Background Workers**: For email and heavy tasks

## Support and Resources

- [Render Documentation](https://render.com/docs)
- [Flask Documentation](https://flask.palletsprojects.com/)
- [PostgreSQL Documentation](https://www.postgresql.org/docs/)

## Rollback Procedure

If deployment fails or has issues:
1. Go to Render dashboard
2. Select your web service
3. Click "Rollback" to previous version
4. Or manually deploy a previous commit

## Environment-Specific Notes

### Development
- Uses SQLite database
- Debug mode enabled
- Detailed error messages

### Production (Render)
- Uses PostgreSQL database
- Debug mode disabled
- Generic error messages
- Secure cookies enabled
- HTTPS enforced

## Maintenance Windows

For major updates:
1. Announce maintenance window to users
2. Export database backup
3. Deploy updates
4. Test thoroughly
5. Monitor for issues

## Cost Estimates

### Free Tier:
- Web Service: $0/month (with limitations)
- PostgreSQL: $0/month (limited storage)
- Total: $0/month

### Recommended Production:
- Web Service (Starter): $7/month
- PostgreSQL (Starter): $7/month
- Total: $14/month

## Next Steps

After successful deployment:
1. ✅ Change admin password
2. ✅ Configure system settings
3. ✅ Add initial data (categories, vendors)
4. ✅ Test all features
5. ✅ Train users
6. ✅ Set up monitoring
7. ✅ Plan backup strategy

## Contact

For issues or questions about deployment, contact your system administrator.
