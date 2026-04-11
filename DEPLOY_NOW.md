# 🚀 Deploy LABMATE to Render - Quick Reference

## ⚡ 5-Minute Checklist

### 1. Pre-Flight Check
```bash
python check_production_ready.py
```
All checks should pass ✅

### 2. Push to Git
```bash
git add .
git commit -m "Production deployment"
git push origin main
```

### 3. Create Database on Render
1. Go to https://render.com
2. New + → PostgreSQL
3. Name: `labmate-db`
4. Click "Create Database"
5. **Copy Internal Database URL** 📋

### 4. Create Web Service
1. New + → Web Service
2. Connect your Git repo
3. Settings:
   - Name: `labmate-web`
   - Build: `./build.sh`
   - Start: `gunicorn --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 120 wsgi:app`

### 5. Set Environment Variables

Click "Add Environment Variable":

```bash
SECRET_KEY = <run: python -c "import secrets; print(secrets.token_hex(32))">
DATABASE_URL = <paste from step 3>
FLASK_ENV = production
SESSION_COOKIE_SECURE = true
```

### 6. Deploy
Click "Create Web Service" → Wait 5-10 minutes

### 7. First Login
1. Visit your app URL
2. Login: `admin@example.com` / `ChangeMe123!`
3. **IMMEDIATELY** go to Profile → Change password

## 🎯 That's It!

**Full guide**: [RENDER_DEPLOYMENT.md](RENDER_DEPLOYMENT.md)

---

**Need help?** Check [PRODUCTION_READY_SUMMARY.md](PRODUCTION_READY_SUMMARY.md)
