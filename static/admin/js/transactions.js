let currentPage = 1;
let currentSearch = '';
let currentType = '';
let currentStatus = '';
let perPage = 20;

async function loadTransactions(page = 1, search = '', type = '', status = '') {
    currentPage = page;
    currentSearch = search;
    currentType = type;
    currentStatus = status;
    
    const tbody = document.getElementById('transactionsTableBody');
    tbody.innerHTML = '<tr><td colspan="7" class="px-6 py-12 text-center text-gray-500">Loading...</td></tr>';
    
    try {
        let url = `/admin/api/transactions?page=${page}&per_page=${perPage}`;
        if (search) url += `&search=${encodeURIComponent(search)}`;
        if (type) url += `&type=${encodeURIComponent(type)}`;
        if (status) url += `&status=${encodeURIComponent(status)}`;
        
        const response = await fetch(url, {
            credentials: 'include'
        });
        const result = await response.json();
        
        if (result.status) {
            displayTransactions(result.data);
            displayPagination(result.pagination);
        } else {
            tbody.innerHTML = '<tr><td colspan="7" class="px-6 py-12 text-center text-red-500">Error loading transactions</td></tr>';
        }
    } catch (error) {
        console.error('Error loading transactions:', error);
        tbody.innerHTML = '<tr><td colspan="7" class="px-6 py-12 text-center text-red-500">Error loading transactions</td></tr>';
    }
}

function displayTransactions(transactions) {
    const tbody = document.getElementById('transactionsTableBody');
    
    if (transactions.length === 0) {
        tbody.innerHTML = '<tr><td colspan="7" class="px-6 py-12 text-center text-gray-500">No transactions found</td></tr>';
        return;
    }
    
    tbody.innerHTML = transactions.map(trx => {
        const isRefund = trx.is_refund || (trx.description || '').startsWith('Refund for transaction') || (trx.description || '').startsWith('Admin refund for transaction');
        const hasBeenRefunded = trx.has_been_refunded;

        const typeBadge = isRefund
            ? '<span class="px-2 py-1 text-xs font-semibold rounded-full bg-purple-100 text-purple-800">Refund</span>'
            : trx.type === 'credit' 
            ? '<span class="px-2 py-1 text-xs font-semibold rounded-full bg-green-100 text-green-800">Credit</span>'
            : trx.type === 'withdrawal'
            ? '<span class="px-2 py-1 text-xs font-semibold rounded-full bg-red-100 text-red-800">Withdrawal</span>'
            : '<span class="px-2 py-1 text-xs font-semibold rounded-full bg-blue-100 text-blue-800">' + trx.type + '</span>';
        
        const statusBadge = trx.status === 'completed' 
            ? '<span class="px-2 py-1 text-xs font-semibold rounded-full bg-green-100 text-green-800">Completed</span>'
            : trx.status === 'pending'
            ? '<span class="px-2 py-1 text-xs font-semibold rounded-full bg-yellow-100 text-yellow-800">Pending</span>'
            : '<span class="px-2 py-1 text-xs font-semibold rounded-full bg-red-100 text-red-800">Failed</span>';

        // Escape values used inside onclick to avoid XSS / quoting issues
        const safeId     = (trx.id || '').replace(/'/g, "\\'");
        const safeEmail  = (trx.user_email || trx.user_id || '').replace(/'/g, "\\'");
        const safeAmount = parseFloat(trx.amount || 0).toFixed(2);
        const safeCurrency = (trx.currency || '').replace(/'/g, "\\'");

        // Already-refunded rows or refund transactions show a pill; credit transactions can be refunded
        const refundBtn = isRefund
            ? `<span class="inline-flex items-center gap-1 px-2 py-1 text-xs font-semibold rounded-full bg-purple-100 text-purple-700 cursor-default">
                 Refund
               </span>`
            : hasBeenRefunded
            ? `<span class="inline-flex items-center gap-1 px-2 py-1 text-xs font-semibold rounded-full bg-purple-100 text-purple-700 cursor-default">
                 <svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/></svg>
                 Refunded
               </span>`
            : trx.type === 'credit'
            ? `<button
                 onclick="markAsRefund('${safeId}', '${safeEmail}', ${safeAmount}, '${safeCurrency}')"
                 class="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-semibold rounded-lg border border-orange-300 text-orange-700 bg-orange-50 hover:bg-orange-100 transition-colors whitespace-nowrap"
                 title="Create a refund debit transaction for this transaction"
               >
                 <svg class="w-3 h-3" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 10h10a8 8 0 018 8v2M3 10l6 6m-6-6l6-6"/></svg>
                 Mark as Refund
               </button>`
            : '';
        
        return `
            <tr class="hover:bg-gray-50 transition-colors ${isRefund ? 'bg-purple-50/40' : ''}">
                <td class="px-6 py-4 whitespace-nowrap">
                    <div>
                        <div class="text-sm font-medium text-gray-900">${trx.user_email || trx.user_id}</div>
                        <div class="text-xs text-gray-500 font-mono">${trx.user_id}</div>
                    </div>
                </td>
                <td class="px-6 py-4 whitespace-nowrap">
                    ${typeBadge}
                </td>
                <td class="px-6 py-4 whitespace-nowrap">
                    <div class="text-sm font-medium text-gray-900">${formatAmount(trx.amount)} ${trx.currency}</div>
                </td>
                <td class="px-6 py-4 whitespace-nowrap">
                    ${statusBadge}
                </td>
                <td class="px-6 py-4 max-w-xs sm:max-w-sm">
                    <div class="text-sm text-gray-600 truncate" title="${(trx.description || '').replace(/"/g, '&quot;')}">${trx.description || '-'}</div>
                    <div class="text-xs text-gray-400 font-mono mt-0.5">${trx.id}</div>
                </td>
                <td class="px-6 py-4 whitespace-nowrap">
                    <div class="text-sm text-gray-600">${formatDate(trx.timestamp)}</div>
                </td>
                <td class="px-6 py-4 whitespace-nowrap">
                    ${refundBtn}
                </td>
            </tr>
        `;
    }).join('');
}

/**
 * Open SweetAlert2 confirmation and POST to the refund endpoint.
 */
async function markAsRefund(trxId, userEmail, originalAmount, currency) {
    if (typeof Swal === 'undefined') {
        alert('SweetAlert2 is not loaded.');
        return;
    }

    const { value: formValues, isConfirmed } = await Swal.fire({
        title: 'Mark as Refund',
        html: `
            <p class="text-sm text-gray-600 mb-4 text-left">
                A refund debit of the specified amount will be deducted from
                <strong>${userEmail}</strong>'s balance. The original transaction
                will remain unchanged.
            </p>
            <div class="text-left space-y-3">
                <div>
                    <label class="block text-xs font-semibold text-gray-700 mb-1">Refund Amount <span class="text-gray-400">(${currency})</span></label>
                    <input id="swal-refund-amount" type="number" step="0.01" min="0.01"
                           value="${originalAmount}"
                           class="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-orange-400" />
                </div>
                <div>
                    <label class="block text-xs font-semibold text-gray-700 mb-1">Admin Note <span class="text-gray-400">(optional)</span></label>
                    <textarea id="swal-refund-note" rows="2" placeholder="Reason for refund..."
                              class="w-full px-3 py-2 border border-gray-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-orange-400 resize-none"></textarea>
                </div>
            </div>
        `,
        showCancelButton: true,
        confirmButtonText: 'Create Refund',
        cancelButtonText: 'Cancel',
        confirmButtonColor: '#ea580c',
        cancelButtonColor: '#6b7280',
        focusConfirm: false,
        preConfirm: () => {
            const amount = parseFloat(document.getElementById('swal-refund-amount').value);
            const note   = document.getElementById('swal-refund-note').value.trim();
            if (!amount || amount <= 0) {
                Swal.showValidationMessage('Please enter a valid positive amount.');
                return false;
            }
            return { amount, note };
        },
        customClass: {
            popup: 'rounded-2xl',
        },
        width: 480,
    });

    if (!isConfirmed || !formValues) return;

    try {
        const response = await fetch(`/admin/api/transactions/${trxId}/refund`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': getCsrfToken(),
            },
            credentials: 'include',
            body: JSON.stringify({ amount: formValues.amount, note: formValues.note }),
        });

        const result = await response.json();

        if (result.status) {
            await Swal.fire({
                title: 'Refund Created',
                html: `
                    <p class="text-sm text-gray-600">
                        A refund debit of <strong>${formatAmount(result.refund.amount)} ${result.refund.currency}</strong>
                        has been deducted from the user's balance.
                    </p>
                    <p class="text-xs text-gray-400 mt-2 font-mono">Refund ID: ${result.refund.id}</p>
                `,
                icon: 'success',
                confirmButtonColor: '#16a34a',
                customClass: { popup: 'rounded-2xl' },
            });
            // Reload current page so the new refund row appears
            loadTransactions(currentPage, currentSearch, currentType, currentStatus);
        } else {
            Swal.fire({
                title: 'Error',
                text: result.message || 'Failed to create refund.',
                icon: 'error',
                confirmButtonColor: '#dc2626',
            });
        }
    } catch (err) {
        console.error('Refund request failed:', err);
        Swal.fire({
            title: 'Network Error',
            text: 'Could not reach the server. Please try again.',
            icon: 'error',
            confirmButtonColor: '#dc2626',
        });
    }
}

// ── Pagination ─────────────────────────────────────────────────────────────

function displayPagination(pagination) {
    const paginationDiv = document.getElementById('pagination');
    
    if (!pagination) {
        paginationDiv.innerHTML = '';
        return;
    }
    
    if (pagination.total_pages <= 1) {
        paginationDiv.innerHTML = `
            <div class="text-sm text-gray-600">
                Showing ${pagination.total_items} of ${pagination.total_items} transactions
            </div>
        `;
        return;
    }
    
    const pages = [];
    const maxPages = 5;
    let startPage = Math.max(1, pagination.current_page - Math.floor(maxPages / 2));
    let endPage = Math.min(pagination.total_pages, startPage + maxPages - 1);
    
    if (endPage - startPage < maxPages - 1) {
        startPage = Math.max(1, endPage - maxPages + 1);
    }
    
    for (let i = startPage; i <= endPage; i++) {
        pages.push(i);
    }
    
    paginationDiv.innerHTML = `
        <div class="flex items-center space-x-2">
            <button 
                onclick="loadTransactions(${pagination.current_page - 1}, '${currentSearch}', '${currentType}', '${currentStatus}')"
                ${!pagination.has_previous ? 'disabled' : ''}
                class="px-4 py-2 border border-gray-300 rounded-lg ${pagination.has_previous ? 'hover:bg-gray-50 text-gray-700' : 'opacity-50 cursor-not-allowed text-gray-400'}"
            >
                Previous
            </button>
            
            ${pages.map(page => `
                <button 
                    onclick="loadTransactions(${page}, '${currentSearch}', '${currentType}', '${currentStatus}')"
                    class="px-4 py-2 border rounded-lg ${page === pagination.current_page ? 'bg-indigo-600 text-white border-indigo-600' : 'border-gray-300 text-gray-700 hover:bg-gray-50'}"
                >
                    ${page}
                </button>
            `).join('')}
            
            <button 
                onclick="loadTransactions(${pagination.current_page + 1}, '${currentSearch}', '${currentType}', '${currentStatus}')"
                ${!pagination.has_next ? 'disabled' : ''}
                class="px-4 py-2 border border-gray-300 rounded-lg ${pagination.has_next ? 'hover:bg-gray-50 text-gray-700' : 'opacity-50 cursor-not-allowed text-gray-400'}"
            >
                Next
            </button>
        </div>
        
        <div class="text-sm text-gray-600">
            Showing ${(pagination.current_page - 1) * pagination.per_page + 1} to ${Math.min(pagination.current_page * pagination.per_page, pagination.total_items)} of ${pagination.total_items} transactions
        </div>
    `;
}

// ── Search / Filter ─────────────────────────────────────────────────────────

let searchTimeout;
function debounceSearch(func, delay = 500) {
    clearTimeout(searchTimeout);
    searchTimeout = setTimeout(func, delay);
}

function searchTransactions() {
    const searchInput  = document.getElementById('searchInput');
    const typeFilter   = document.getElementById('typeFilter');
    const statusFilter = document.getElementById('statusFilter');
    loadTransactions(1, searchInput.value, typeFilter.value, statusFilter.value);
}

function resetSearch() {
    document.getElementById('searchInput').value  = '';
    document.getElementById('typeFilter').value   = '';
    document.getElementById('statusFilter').value = '';
    loadTransactions(1, '', '', '');
}

function setupRealTimeSearch() {
    const searchInput  = document.getElementById('searchInput');
    const typeFilter   = document.getElementById('typeFilter');
    const statusFilter = document.getElementById('statusFilter');
    
    if (searchInput) {
        searchInput.addEventListener('input', e => {
            debounceSearch(() => {
                loadTransactions(1, e.target.value, typeFilter?.value || '', statusFilter?.value || '');
            }, 500);
        });
    }
    
    if (typeFilter) {
        typeFilter.addEventListener('change', e => {
            loadTransactions(1, searchInput?.value || '', e.target.value, statusFilter?.value || '');
        });
    }
    
    if (statusFilter) {
        statusFilter.addEventListener('change', e => {
            loadTransactions(1, searchInput?.value || '', typeFilter?.value || '', e.target.value);
        });
    }
}

function initRealTimeSearch() {
    setTimeout(() => { setupRealTimeSearch(); }, 100);
}

if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initRealTimeSearch);
} else {
    initRealTimeSearch();
}

// ── Helpers ─────────────────────────────────────────────────────────────────

function formatAmount(amount) {
    return new Intl.NumberFormat('en-NG', {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
    }).format(amount);
}

function formatDate(dateString) {
    if (!dateString) return 'N/A';
    const date = new Date(dateString);
    return date.toLocaleDateString('en-US', {
        year: 'numeric', month: 'short', day: 'numeric',
        hour: '2-digit', minute: '2-digit',
    });
}

function getCsrfToken() {
    let cookieValue = null;
    if (document.cookie && document.cookie !== '') {
        for (const cookie of document.cookie.split(';')) {
            const c = cookie.trim();
            if (c.startsWith('csrftoken=')) {
                cookieValue = decodeURIComponent(c.substring('csrftoken='.length));
                break;
            }
        }
    }
    return cookieValue || '';
}
