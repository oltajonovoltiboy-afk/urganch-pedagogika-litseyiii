import json
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q, Count
from django.http import FileResponse, Http404, JsonResponse, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from django.utils.http import url_has_allowed_host_and_scheme
from .forms import RegisterForm, BookForm, ContactForm
from .models import (Book, Favorite, ReadingEvent, ReadingProgress, Category, Quiz,
                     QuizAttempt, Notification)

def home(request):
    query = request.GET.get('q', '').strip()
    subject = request.GET.get('subject', '').strip()
    language = request.GET.get('language', '').strip()
    category_id = request.GET.get('category', '').strip()
    books = Book.objects.filter(approved=True).select_related('category')
    if query:
        # Search the main metadata fields; case-insensitive and accent-safe at DB level.
        books = books.filter(Q(title__icontains=query) | Q(author__icontains=query) | Q(subject__icontains=query) | Q(description__icontains=query) | Q(isbn__icontains=query) | Q(category__name__icontains=query))
    if subject: books = books.filter(subject__iexact=subject)
    if language: books = books.filter(language__iexact=language)
    if category_id.isdigit(): books = books.filter(category_id=int(category_id))
    paginator = Paginator(books, 12)
    page_obj = paginator.get_page(request.GET.get('page'))
    favorites = set(Favorite.objects.filter(user=request.user).values_list('book_id', flat=True)) if request.user.is_authenticated else set()
    subjects = Book.objects.filter(approved=True).exclude(subject='').values_list('subject', flat=True).distinct().order_by('subject')
    languages = Book.objects.filter(approved=True).values_list('language', flat=True).distinct().order_by('language')
    return render(request, 'catalog/home.html', {
        'books': page_obj.object_list, 'page_obj': page_obj, 'query': query, 'favorites': favorites,
        'categories': Category.objects.all(), 'subjects': subjects, 'languages': languages,
        'selected_subject': subject, 'selected_language': language, 'selected_category': category_id,
        'featured_books': Book.objects.filter(approved=True, featured=True)[:4],
        'book_count': Book.objects.filter(approved=True).count(),
        'quiz_count': Quiz.objects.filter(is_published=True).count(),
    })

def register(request):
    if request.user.is_authenticated: return redirect('home')
    form = RegisterForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save(commit=False); user.role = 'student'; user.save()
        login(request, user)
        messages.success(request, 'Hisobingiz yaratildi. Raqamli kutubxonaga xush kelibsiz!')
        return redirect('dashboard')
    return render(request, 'catalog/form_page.html', {'form': form, 'title': 'Ro‘yxatdan o‘tish', 'subtitle':'Kutubxona xizmatlaridan foydalanish uchun hisob yarating.'})

def login_view(request):
    if request.user.is_authenticated: return redirect('dashboard')
    error = None
    if request.method == 'POST':
        user = authenticate(request, username=request.POST.get('username','').strip(), password=request.POST.get('password',''))
        if user is not None and user.is_active:
            login(request, user)
            next_url = request.POST.get('next') or request.GET.get('next') or ''
            if url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()): return redirect(next_url)
            return redirect('dashboard')
        error = 'Login yoki parol noto‘g‘ri.'
    return render(request, 'catalog/login.html', {'error': error, 'next': request.GET.get('next','')})

@require_POST
def logout_view(request):
    logout(request); messages.info(request, 'Tizimdan xavfsiz chiqdingiz.'); return redirect('home')

def book_detail(request, pk):
    book = get_object_or_404(Book.objects.select_related('category'), pk=pk, approved=True)
    Book.objects.filter(pk=pk).update(view_count=book.view_count + 1)
    ReadingEvent.objects.create(user=request.user if request.user.is_authenticated else None, book=book, event_type='open')
    progress = ReadingProgress.objects.filter(user=request.user, book=book).first() if request.user.is_authenticated else None
    is_favorite = request.user.is_authenticated and Favorite.objects.filter(user=request.user, book=book).exists()
    return render(request, 'catalog/book_detail.html', {'book': book, 'progress': progress, 'is_favorite': is_favorite})

@login_required
def book_pdf(request, pk):
    book = get_object_or_404(Book, pk=pk, approved=True)
    if book.pdf_file:
        ReadingEvent.objects.create(user=request.user, book=book, event_type='open')
        progress, _ = ReadingProgress.objects.get_or_create(user=request.user, book=book)
        return render(request, 'catalog/reader.html', {'book': book, 'progress': progress})
    if book.external_url: return redirect(book.external_url)
    raise Http404('Bu kitob uchun PDF hali yuklanmagan.')

@login_required
def book_pdf_file(request, pk):
    book = get_object_or_404(Book, pk=pk, approved=True)
    if not book.pdf_file:
        if book.external_url: return redirect(book.external_url)
        raise Http404('Bu kitob uchun PDF hali yuklanmagan.')
    # Stream the PDF through an authenticated endpoint; do not expose a public media URL in the reader.
    safe_name = ''.join(ch for ch in book.title if ch.isalnum() or ch in (' ', '-', '_')).strip()[:100] or 'kitob'
    return FileResponse(book.pdf_file.open('rb'), content_type='application/pdf', as_attachment=False, filename=f'{safe_name}.pdf')

@login_required
@require_POST
def save_progress(request, pk):
    book = get_object_or_404(Book, pk=pk, approved=True)
    try:
        data = json.loads(request.body or '{}')
        page = max(1, min(int(data.get('page', 1)), 1000000))
        total = max(0, min(int(data.get('total', 0)), 1000000))
    except (ValueError, TypeError, json.JSONDecodeError): return JsonResponse({'ok': False, 'error': 'Noto‘g‘ri ma’lumot'}, status=400)
    progress, _ = ReadingProgress.objects.get_or_create(user=request.user, book=book)
    progress.current_page = page; progress.total_pages = total; progress.save(update_fields=['current_page','total_pages','updated_at'])
    return JsonResponse({'ok': True, 'page': progress.current_page, 'percent': progress.percent})

@login_required
@require_POST
def toggle_favorite(request, pk):
    book = get_object_or_404(Book, pk=pk, approved=True)
    obj, created = Favorite.objects.get_or_create(user=request.user, book=book)
    if not created: obj.delete()
    messages.success(request, 'Sevimlilar ro‘yxati yangilandi.')
    next_url = request.POST.get('next') or 'home'
    return redirect(next_url if url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()) else 'home')

@login_required
def favorites(request):
    books = Book.objects.filter(favorites__user=request.user, approved=True).select_related('category')
    return render(request, 'catalog/favorites.html', {'books': books})

@login_required
def dashboard(request):
    progress = ReadingProgress.objects.filter(user=request.user).select_related('book').order_by('-updated_at')[:6]
    favorites = Book.objects.filter(favorites__user=request.user, approved=True)[:6]
    attempts = QuizAttempt.objects.filter(user=request.user).select_related('quiz').order_by('-created_at')[:5]
    notifications = request.user.notifications.filter(is_read=False)[:5]
    return render(request, 'catalog/dashboard.html', {'progress':progress,'favorites':favorites,'attempts':attempts,'notifications':notifications})

@login_required
def upload_book(request):
    if request.user.role not in ('teacher', 'librarian') and not request.user.is_staff: raise PermissionDenied
    form = BookForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        book = form.save(commit=False); book.submitted_by = request.user
        book.approved = bool(request.user.is_staff or request.user.role == 'librarian'); book.save()
        messages.success(request, 'Kitob qabul qilindi. Tasdiqlash talab qilinsa, moderator tekshiruvidan keyin katalogda chiqadi.')
        return redirect('dashboard')
    return render(request, 'catalog/form_page.html', {'form': form, 'title': 'Kitob yuborish', 'subtitle':'Kitob ma’lumotlarini to‘ldiring. Nashr katalogga chiqishidan oldin tekshirilishi mumkin.'})

def contact(request):
    form = ContactForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        form.save(); messages.success(request, 'Murojaatingiz yuborildi. Rahmat!'); return redirect('contact')
    return render(request, 'catalog/form_page.html', {'form': form, 'title': 'Biz bilan bog‘lanish', 'subtitle':'Taklif va xabarlaringiz kutubxonani yaxshilashga yordam beradi.'})

@login_required
def create_quiz(request):
    if request.user.role not in ('teacher', 'librarian') and not request.user.is_staff:
        raise PermissionDenied
    errors = []
    if request.method == 'POST':
        title = request.POST.get('title', '').strip()[:200]
        subject = request.POST.get('subject', '').strip()[:100]
        description = request.POST.get('description', '').strip()[:3000]
        prepared = []
        if not title:
            errors.append('Test nomini kiriting.')
        for i in range(1, 6):
            text = request.POST.get(f'question_{i}', '').strip()[:1000]
            if not text:
                continue
            options = [request.POST.get(f'option_{i}_{j}', '').strip()[:500] for j in range(1, 5)]
            nonempty = [(idx + 1, value) for idx, value in enumerate(options) if value]
            correct = request.POST.get(f'correct_{i}', '')
            if len(nonempty) < 2:
                errors.append(f'{i}-savol uchun kamida 2 ta javob variantini kiriting.')
            elif correct not in {str(idx) for idx, _ in nonempty}:
                errors.append(f'{i}-savol uchun to‘g‘ri javobni belgilang.')
            else:
                prepared.append((text, nonempty, int(correct)))
        if not prepared:
            errors.append('Kamida bitta savol kiriting.')
        if not errors:
            quiz = Quiz.objects.create(title=title, subject=subject, description=description,
                created_by=request.user, is_published=bool(request.user.is_staff or request.user.role == 'librarian'))
            from .models import Question, AnswerOption
            for order, (text, options, correct) in enumerate(prepared, start=1):
                question = Question.objects.create(quiz=quiz, text=text, order=order)
                for index, option_text in options:
                    AnswerOption.objects.create(question=question, text=option_text, is_correct=(index == correct))
            if quiz.is_published:
                messages.success(request, 'Test yaratildi va nashr qilindi.')
            else:
                messages.success(request, 'Test yuborildi. Administrator tekshirganidan keyin e’lon qilinadi.')
            return redirect('dashboard')
    return render(request, 'catalog/create_quiz.html', {'errors': errors, 'question_numbers': range(1, 6), 'option_numbers': range(1, 5)})

def quiz_list(request):
    quizzes = Quiz.objects.filter(is_published=True).annotate(num_questions=Count('questions')).order_by('title')
    return render(request, 'catalog/quiz_list.html', {'quizzes':quizzes})

@login_required
def take_quiz(request, pk):
    quiz = get_object_or_404(Quiz.objects.prefetch_related('questions__options'), pk=pk, is_published=True)
    questions = list(quiz.questions.all())
    if request.method == 'POST':
        score = 0
        for question in questions:
            answer_id = request.POST.get(f'q_{question.pk}')
            if answer_id and question.options.filter(pk=answer_id, is_correct=True).exists(): score += 1
        attempt = QuizAttempt.objects.create(user=request.user, quiz=quiz, score=score, total=len(questions))
        messages.success(request, f'Test yakunlandi: {score}/{len(questions)} ({attempt.percent}%).')
        return redirect('quiz_result', pk=attempt.pk)
    return render(request, 'catalog/take_quiz.html', {'quiz':quiz,'questions':questions})

@login_required
def quiz_result(request, pk):
    attempt = get_object_or_404(QuizAttempt.objects.select_related('quiz'), pk=pk, user=request.user)
    return render(request, 'catalog/quiz_result.html', {'attempt':attempt})

@login_required
@require_POST
def mark_notification_read(request, pk):
    note = get_object_or_404(Notification, pk=pk, user=request.user); note.is_read = True; note.save(update_fields=['is_read'])
    return redirect('dashboard')

@login_required
@require_POST
def ai_librarian(request):
    """Grounded catalogue helper; does not pretend to be a configured external AI model."""
    try: data = json.loads(request.body or '{}'); question = str(data.get('question','')).strip()[:500]
    except (json.JSONDecodeError, AttributeError): return JsonResponse({'answer':'Savolni qayta yuboring.','sources':[]}, status=400)
    if len(question) < 3: return JsonResponse({'answer':'Iltimos, savolingizni biroz batafsilroq yozing.','sources':[]})
    terms = [t for t in question.replace('?',' ').replace(',',' ').split() if len(t) > 2][:12]
    qs = Book.objects.filter(approved=True)
    query = Q()
    for term in terms: query |= Q(title__icontains=term) | Q(author__icontains=term) | Q(subject__icontains=term) | Q(description__icontains=term)
    matches = list(qs.filter(query).distinct()[:5]) if terms else []
    if matches:
        sources = [{'title':b.title,'author':b.author,'url':f'/kitob/{b.pk}/'} for b in matches]
        answer = 'Katalogdan savolingizga aloqador bo‘lishi mumkin bo‘lgan manbalarni topdim. Kitob tavsiflari to‘liq javob bermasligi mumkin — manbani ochib tekshiring.\n\n' + '\n'.join(f'• {b.title} — {b.author}' for b in matches)
    else:
        sources=[]; answer='Hozirgi katalogdagi ma’lumotlardan aniq mos manba topilmadi. Boshqa kalit so‘z bilan qidiring yoki kutubxonachiga murojaat qiling. Bu yordamchi hozircha katalog qidiruvi bilan ishlaydi; tashqi generativ AI xizmati ulanmagan.'
    return JsonResponse({'answer':answer,'sources':sources})


def service_worker(request):
    from pathlib import Path
    source = Path(__file__).resolve().parent / 'static' / 'catalog' / 'sw.js'
    response = HttpResponse(source.read_text(encoding='utf-8'), content_type='application/javascript; charset=utf-8')
    response['Service-Worker-Allowed'] = '/'
    response['Cache-Control'] = 'no-cache'
    return response
