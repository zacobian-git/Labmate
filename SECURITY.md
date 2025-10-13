# Security Policy

## Supported Versions

Currently supported versions with security updates:

| Version | Supported          |
| ------- | ------------------ |
| 1.0.x   | :white_check_mark: |

## Security Features

### Authentication & Authorization
- Secure password hashing using Werkzeug's `generate_password_hash`
- Role-based access control (Admin, Staff, Purchase Manager, Viewer)
- Session management with Flask-Login
- Login required decorators on protected routes

### Data Protection
- CSRF protection via Flask-WTF
- Secure session cookies (HTTPOnly, Secure, SameSite)
- SQL injection prevention through SQLAlchemy ORM
- File upload validation and sanitization
- Maximum file size limits (16MB)

### Production Security
- Environment-based configuration
- Secure SECRET_KEY requirement in production
- HTTPS enforcement via Render.com
- Database connection pooling with health checks
- Error handling without information disclosure

## Security Best Practices

### For Administrators

1. **Change Default Credentials**
   - Immediately change the default admin password after first login
   - Use strong, unique passwords for all accounts

2. **Environment Variables**
   - Never commit `.env` files to version control
   - Use strong, randomly generated SECRET_KEY
   - Rotate credentials regularly

3. **User Management**
   - Follow principle of least privilege
   - Regularly audit user accounts and permissions
   - Remove inactive user accounts

4. **File Uploads**
   - Only upload files from trusted sources
   - Regularly review uploaded files
   - Consider implementing virus scanning for production

5. **Database Backups**
   - Regularly backup your database
   - Test backup restoration procedures
   - Store backups securely

6. **Monitoring**
   - Regularly review application logs
   - Monitor for suspicious activity
   - Set up alerts for critical errors

### For Developers

1. **Code Security**
   - Always use parameterized queries (SQLAlchemy ORM)
   - Validate and sanitize all user inputs
   - Use `secure_filename()` for file uploads
   - Never expose sensitive data in logs or error messages

2. **Dependencies**
   - Keep all dependencies up to date
   - Regularly run `pip list --outdated`
   - Review security advisories for dependencies

3. **Testing**
   - Test authentication and authorization
   - Validate input sanitization
   - Test file upload restrictions

## Reporting a Vulnerability

If you discover a security vulnerability, please follow these steps:

1. **Do Not** disclose the vulnerability publicly
2. Email details to your system administrator
3. Include:
   - Description of the vulnerability
   - Steps to reproduce
   - Potential impact
   - Suggested fix (if any)

### Response Timeline

- **Initial Response**: Within 48 hours
- **Status Update**: Within 7 days
- **Fix Timeline**: Depends on severity
  - Critical: Within 24-48 hours
  - High: Within 7 days
  - Medium: Within 30 days
  - Low: Next release cycle

## Known Security Considerations

### File Storage
- Uploaded files are stored on the server filesystem
- For production, consider using external storage (S3, etc.)
- Render.com free tier has ephemeral storage

### Email Security
- Email credentials stored in environment variables
- Use app-specific passwords when possible
- Consider using OAuth2 for email authentication

### Session Management
- Sessions stored server-side
- Consider Redis for distributed deployments
- Session timeout set to 24 hours

## Security Checklist for Deployment

- [ ] Changed default admin credentials
- [ ] Set strong SECRET_KEY
- [ ] Configured HTTPS (automatic on Render)
- [ ] Set secure environment variables
- [ ] Enabled database backups
- [ ] Configured email notifications
- [ ] Reviewed user permissions
- [ ] Set up monitoring and logging
- [ ] Tested error handling
- [ ] Documented security procedures

## Compliance Notes

This application handles:
- User authentication data
- Inventory and purchase information
- Vendor contact information
- Financial data (purchase orders, bills)

Ensure compliance with:
- Your organization's data protection policies
- Relevant data privacy regulations
- Industry-specific security standards

## Updates and Patches

Security updates will be released as needed. To update:

```bash
git pull origin main
pip install -r requirements.txt --upgrade
flask db upgrade
```

Always test updates in a development environment first.

## Additional Resources

- [OWASP Top 10](https://owasp.org/www-project-top-ten/)
- [Flask Security Best Practices](https://flask.palletsprojects.com/en/latest/security/)
- [SQLAlchemy Security](https://docs.sqlalchemy.org/en/latest/faq/security.html)

## Contact

For security concerns, contact your system administrator or IT security team.
