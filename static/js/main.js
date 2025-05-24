// Main JavaScript for Lab Inventory Management System

document.addEventListener('DOMContentLoaded', () => {
    // Bootstrap tooltips & popovers
    document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach(el => new bootstrap.Tooltip(el));
    document.querySelectorAll('[data-bs-toggle="popover"]').forEach(el => new bootstrap.Popover(el));

    // Auto-hide alerts after 5s
    setTimeout(() => {
        document.querySelectorAll('.alert').forEach(alert => {
            if (alert.classList.contains('show')) {
                bootstrap.Alert.getOrCreateInstance(alert).close();
            }
        });
    }, 5000);

    // Confirm delete
    document.querySelectorAll('.delete-confirm').forEach(btn => {
        btn.addEventListener('click', e => {
            if (!confirm('Are you sure you want to delete this item? This action cannot be undone.')) {
                e.preventDefault();
            }
        });
    });

    // Category filter for inventory
    const categoryFilter = document.getElementById('category-filter');
    if (categoryFilter) {
        categoryFilter.addEventListener('change', function() {
            const category = this.value;
            document.querySelectorAll('.filterable-table tbody tr').forEach(row => {
                row.style.display = (!category || row.dataset.category === category) ? '' : 'none';
            });
        });
    }

    // Search filter for tables
    const searchInput = document.getElementById('search-input');
    if (searchInput) {
        searchInput.addEventListener('input', function() {
            const searchTerm = this.value.toLowerCase();
            document.querySelectorAll('.searchable-table tbody tr').forEach(row => {
                row.style.display = row.textContent.toLowerCase().includes(searchTerm) ? '' : 'none';
            });
        });
    }

    // Datepicker fallback (native)
    document.querySelectorAll('.datepicker').forEach(input => { input.type = 'date'; });
});