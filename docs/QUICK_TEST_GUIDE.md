# ⚡ Quick Test Guide

## 🚀 Start Testing in 3 Steps

### 1. Run Automated Tests
```bash
python test_app.py
```
✅ Should show: "ALL TESTS PASSED!"

### 2. Start Application
```bash
python app.py
```
✅ Should start at: http://127.0.0.1:5000

### 3. Open Browser
Navigate to: **http://127.0.0.1:5000**

---

## 🔑 Login Credentials

**Email**: `admin@example.com`  
**Password**: `admin123`

---

## ✅ 5-Minute Quick Test

### Test 1: Login (30 seconds)
- [ ] Open http://127.0.0.1:5000
- [ ] Login with credentials above
- [ ] Should see dashboard

### Test 2: Add Inventory (1 minute)
- [ ] Go to Inventory → Add Item
- [ ] Fill in: Name, Category, Quantity, Price
- [ ] Save
- [ ] Should appear in list

### Test 3: Create Vendor (1 minute)
- [ ] Go to Purchasing → Vendors → Add
- [ ] Fill in: Name, Email, Phone
- [ ] Save
- [ ] Should appear in list

### Test 4: Create Purchase Order (1.5 minutes)
- [ ] Go to Purchasing → Purchase Orders → Create
- [ ] Select vendor
- [ ] Add item
- [ ] Save
- [ ] Should appear in list

### Test 5: Health Check (30 seconds)
- [ ] Visit: http://127.0.0.1:5000/health
- [ ] Should show: `{"status": "healthy"}`

**If all 5 tests pass → Ready to deploy! 🎉**

---

## 🐛 Common Issues

### Can't Login?
- Check credentials are correct
- Clear browser cache
- Check app is running

### Page Not Loading?
- Check app is running: `python app.py`
- Check URL: http://127.0.0.1:5000
- Try different browser

### Database Error?
- Check .env file exists
- Check DATABASE_URL is set
- Run: `python test_app.py`

---

## 🛑 Stop Testing

Press `Ctrl+C` in terminal to stop the app

---

## 📋 Full Testing

For comprehensive testing, see:
- **MANUAL_TESTING_GUIDE.md** - Complete checklist
- **TESTING_SUMMARY.md** - Test results

---

## 🚀 Ready to Deploy?

If quick tests pass:
1. Stop app (Ctrl+C)
2. Read DEPLOYMENT.md
3. Deploy to Render.com

---

**Happy Testing! 🧪**
