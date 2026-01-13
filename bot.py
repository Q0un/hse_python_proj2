import os
import logging
from datetime import datetime
from typing import Optional

import requests
from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
import asyncio

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s'
)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN")
WEATHER_API_KEY = os.getenv("WEATHER_API_KEY")

users = {}

bot = Bot(token=BOT_TOKEN)
storage = MemoryStorage()
dp = Dispatcher(storage=storage)
router = Router()


class ProfileSetup(StatesGroup):
    weight = State()
    height = State()
    age = State()
    activity = State()
    city = State()
    calorie_goal = State()


class LogFoodState(StatesGroup):
    waiting_for_grams = State()


def get_weather(city: str) -> Optional[dict]:
    """Получает текущую погоду для города через OpenWeatherMap API"""
    try:
        url = f"http://api.openweathermap.org/data/2.5/weather?q={city}&appid={WEATHER_API_KEY}&units=metric&lang=ru"
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            data = response.json()
            return {
                "temp": data["main"]["temp"],
                "description": data["weather"][0]["description"]
            }
    except Exception as e:
        logger.error(f"Ошибка получения погоды: {e}")
    return None


def get_food_info(product_name: str) -> Optional[dict]:
    """Получает информацию о продукте через OpenFoodFacts API"""
    try:
        url = f"https://world.openfoodfacts.org/cgi/search.pl?action=process&search_terms={product_name}&json=true"
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            data = response.json()
            products = data.get('products', [])
            if products:
                first_product = products[0]
                return {
                    'name': first_product.get('product_name', product_name),
                    'calories': first_product.get('nutriments', {}).get('energy-kcal_100g', 0)
                }
    except Exception as e:
        logger.error(f"Ошибка получения информации о продукте: {e}")
    return None


def calculate_water_goal(weight: int, activity: int, temperature: float) -> int:
    """
    Рассчитывает дневную норму воды
    Формула: Вес * 30 мл + 500 мл за каждые 30 мин активности + 500-1000 мл за жаркую погоду
    """
    base = weight * 30
    activity_bonus = (activity // 30) * 500
    
    weather_bonus = 0
    if temperature > 25:
        weather_bonus = 500
    if temperature > 30:
        weather_bonus = 1000
    
    return base + activity_bonus + weather_bonus


def calculate_calorie_goal(weight: int, height: int, age: int, activity: int) -> int:
    """
    Рассчитывает дневную норму калорий
    Формула: 10 * вес + 6.25 * рост - 5 * возраст + активность
    """
    base = int(10 * weight + 6.25 * height - 5 * age)
    
    if activity < 30:
        activity_bonus = 200
    elif activity < 60:
        activity_bonus = 300
    else:
        activity_bonus = 400
    
    return base + activity_bonus


def get_workout_calories(workout_type: str, duration: int) -> int:
    """Рассчитывает сожжённые калории за тренировку"""
    calories_per_minute = {
        "бег": 10,
        "ходьба": 4,
        "плавание": 8,
        "велосипед": 7,
        "кардио": 8,
    }
    
    base_calories = calories_per_minute.get(workout_type.lower(), 6)
    
    return base_calories * duration


def init_user(user_id: int) -> dict:
    """Инициализирует данные нового пользователя"""
    if user_id not in users:
        users[user_id] = {
            "weight": None,
            "height": None,
            "age": None,
            "activity": 0,
            "city": None,
            "water_goal": 2000,
            "calorie_goal": 2000,
            "logged_water": 0,
            "logged_calories": 0,
            "burned_calories": 0,
            "last_reset": datetime.now().date()
        }
    return users[user_id]


def reset_daily_stats(user_id: int):
    """Сбрасывает дневную статистику, если наступил новый день"""
    user = users.get(user_id)
    if user and user.get("last_reset") != datetime.now().date():
        user["logged_water"] = 0
        user["logged_calories"] = 0
        user["burned_calories"] = 0
        user["last_reset"] = datetime.now().date()


@router.message(CommandStart())
async def cmd_start(message: Message):
    """Обработчик команды /start"""
    logger.info(f"Пользователь {message.from_user.id} запустил бота")
    init_user(message.from_user.id)
    
    await message.answer(
        "Привет! Я бот для трекинга воды, калорий и активности.\n\n"
        "Доступные команды:\n"
        "/set_profile - настроить профиль\n"
        "/log_water <мл> - записать выпитую воду\n"
        "/log_food <название> - записать съеденную еду\n"
        "/log_workout <тип> <минуты> - записать тренировку\n"
        "/check_progress - посмотреть прогресс\n"
        "/help - помощь"
    )


@router.message(Command("help"))
async def cmd_help(message: Message):
    """Обработчик команды /help"""
    logger.info(f"Пользователь {message.from_user.id} запросил помощь")
    
    await message.answer(
        "Справка по командам:\n\n"
        "/set_profile - настройка профиля\n"
        "Введите вес, рост, возраст, активность и город.\n\n"
        "/log_water <количество>\n"
        "Пример: /log_water 250\n\n"
        "/log_food <название продукта>\n"
        "Пример: /log_food банан\n\n"
        "/log_workout <тип> <минуты>\n"
        "Типы: бег, ходьба, плавание, велосипед, кардио\n"
        "Пример: /log_workout бег 30\n\n"
        "/check_progress - текущий прогресс"
    )


# ============== Настройка профиля ==============

@router.message(Command("set_profile"))
async def cmd_set_profile(message: Message, state: FSMContext):
    """Начало настройки профиля"""
    logger.info(f"Пользователь {message.from_user.id} начал настройку профиля")
    init_user(message.from_user.id)
    
    await state.set_state(ProfileSetup.weight)
    await message.answer("Настройка профиля\n\nВведите ваш вес (в кг):")


@router.message(ProfileSetup.weight)
async def process_weight(message: Message, state: FSMContext):
    """Обработка ввода веса"""
    try:
        weight = int(message.text)
        if weight < 20 or weight > 300:
            await message.answer("Пожалуйста, введите корректный вес (20-300 кг):")
            return
        
        await state.update_data(weight=weight)
        await state.set_state(ProfileSetup.height)
        await message.answer("Введите ваш рост (в см):")
    except ValueError:
        await message.answer("Пожалуйста, введите число:")


@router.message(ProfileSetup.height)
async def process_height(message: Message, state: FSMContext):
    """Обработка ввода роста"""
    try:
        height = int(message.text)
        if height < 100 or height > 250:
            await message.answer("Пожалуйста, введите корректный рост (100-250 см):")
            return
        
        await state.update_data(height=height)
        await state.set_state(ProfileSetup.age)
        await message.answer("Введите ваш возраст:")
    except ValueError:
        await message.answer("Пожалуйста, введите число:")


@router.message(ProfileSetup.age)
async def process_age(message: Message, state: FSMContext):
    """Обработка ввода возраста"""
    try:
        age = int(message.text)
        if age < 5 or age > 120:
            await message.answer("Пожалуйста, введите корректный возраст (5-120):")
            return
        
        await state.update_data(age=age)
        await state.set_state(ProfileSetup.activity)
        await message.answer("Сколько минут активности у вас в день?")
    except ValueError:
        await message.answer("Пожалуйста, введите число:")


@router.message(ProfileSetup.activity)
async def process_activity(message: Message, state: FSMContext):
    """Обработка ввода активности"""
    try:
        activity = int(message.text)
        if activity < 0 or activity > 480:
            await message.answer("Пожалуйста, введите корректное количество минут (0-480):")
            return
        
        await state.update_data(activity=activity)
        await state.set_state(ProfileSetup.city)
        await message.answer("В каком городе вы находитесь? (на английском, например: Moscow)")
    except ValueError:
        await message.answer("Пожалуйста, введите число:")


@router.message(ProfileSetup.city)
async def process_city(message: Message, state: FSMContext):
    """Обработка ввода города"""
    city = message.text.strip()
    
    weather = get_weather(city)
    if not weather:
        await message.answer("⚠️ Не удалось найти погоду для этого города. Попробуйте другой город:")
        return
    
    await state.update_data(city=city, temperature=weather["temp"])
    await state.set_state(ProfileSetup.calorie_goal)
    
    data = await state.get_data()
    recommended_calories = calculate_calorie_goal(
        data["weight"], data["height"], data["age"], data["activity"]
    )
    
    await message.answer(
        f"Текущая температура в {city}: {weather['temp']}°C ({weather['description']})\n\n"
        f"Рекомендуемая норма калорий: {recommended_calories} ккал\n\n"
        f"Введите желаемую норму калорий или нажмите /skip для использования рекомендуемой:"
    )


@router.message(Command("skip"), ProfileSetup.calorie_goal)
async def skip_calorie_goal(message: Message, state: FSMContext):
    """Пропуск ручного ввода нормы калорий"""
    data = await state.get_data()
    
    recommended_calories = calculate_calorie_goal(
        data["weight"], data["height"], data["age"], data["activity"]
    )
    
    await state.update_data(calorie_goal=recommended_calories)
    await finish_profile_setup(message, state)


@router.message(ProfileSetup.calorie_goal)
async def process_calorie_goal(message: Message, state: FSMContext):
    """Обработка ввода нормы калорий"""
    try:
        calorie_goal = int(message.text)
        if calorie_goal < 0 or calorie_goal > 5000:
            await message.answer("Пожалуйста, введите корректное значение (0-5000 ккал):")
            return
        
        await state.update_data(calorie_goal=calorie_goal)
        await finish_profile_setup(message, state)
    except ValueError:
        await message.answer("Пожалуйста, введите число или /skip:")


async def finish_profile_setup(message: Message, state: FSMContext):
    """Завершение настройки профиля"""
    data = await state.get_data()
    user_id = message.from_user.id
    
    water_goal = calculate_water_goal(
        data["weight"], data["activity"], data.get("temperature", 20)
    )
    
    users[user_id] = {
        "weight": data["weight"],
        "height": data["height"],
        "age": data["age"],
        "activity": data["activity"],
        "city": data["city"],
        "water_goal": water_goal,
        "calorie_goal": data.get("calorie_goal", calculate_calorie_goal(
            data["weight"], data["height"], data["age"], data["activity"]
        )),
        "logged_water": 0,
        "logged_calories": 0,
        "burned_calories": 0,
        "last_reset": datetime.now().date()
    }
    
    logger.info(f"Пользователь {user_id} настроил профиль: {users[user_id]}")
    
    await state.clear()
    await message.answer(
        "Профиль успешно настроен!\n\n"
        f"Ваши параметры:\n"
        f"• Вес: {data['weight']} кг\n"
        f"• Рост: {data['height']} см\n"
        f"• Возраст: {data['age']} лет\n"
        f"• Активность: {data['activity']} мин/день\n"
        f"• Город: {data['city']}\n\n"
        f"Ваши цели на день:\n"
        f"• Вода: {water_goal} мл\n"
        f"• Калории: {users[user_id]['calorie_goal']} ккал"
    )


@router.message(Command("log_water"))
async def cmd_log_water(message: Message):
    """Логирование выпитой воды"""
    user_id = message.from_user.id
    init_user(user_id)
    reset_daily_stats(user_id)
    
    args = message.text.split()
    if len(args) < 2:
        await message.answer("Укажите количество воды.\nПример: /log_water 250")
        return
    
    try:
        amount = int(args[1])
        if amount <= 0:
            await message.answer("Количество должно быть положительным числом.")
            return
        
        users[user_id]["logged_water"] += amount
        logged = users[user_id]["logged_water"]
        goal = users[user_id]["water_goal"]
        remaining = max(0, goal - logged)
        
        logger.info(f"Пользователь {user_id} записал воду: {amount} мл")
        
        if logged >= goal:
            await message.answer(
                f"Записано: {amount} мл воды.\n\n"
                f"Отлично! Вы выполнили дневную норму!\n"
                f"Выпито: {logged} мл из {goal} мл."
            )
        else:
            await message.answer(
                f"Записано: {amount} мл воды.\n\n"
                f"Выпито: {logged} мл из {goal} мл.\n"
                f"Осталось: {remaining} мл."
            )
    except ValueError:
        await message.answer("Укажите корректное число.\nПример: /log_water 250")


@router.message(Command("log_food"))
async def cmd_log_food(message: Message, state: FSMContext):
    """Логирование съеденной еды"""
    user_id = message.from_user.id
    init_user(user_id)
    reset_daily_stats(user_id)
    
    args = message.text.split(maxsplit=1)
    if len(args) < 2:
        await message.answer("Укажите название продукта.\nПример: /log_food банан")
        return
    
    product_name = args[1]
    food_info = get_food_info(product_name)
    
    if food_info and food_info.get("calories"):
        calories = food_info["calories"]
        await state.update_data(
            food_name=food_info.get("name", product_name),
            calories_per_100g=calories
        )
        await state.set_state(LogFoodState.waiting_for_grams)
        
        logger.info(f"Пользователь {user_id} ищет продукт: {product_name}")
        
        await message.answer(
            f"{food_info.get('name', product_name)} — {calories} ккал на 100 г.\n\n"
            f"Сколько грамм вы съели?"
        )
    else:
        await message.answer(
            f"Не удалось найти информацию о продукте '{product_name}'.\n"
            f"Попробуйте написать название на английском или выбрать другой продукт."
        )


@router.message(LogFoodState.waiting_for_grams)
async def process_food_grams(message: Message, state: FSMContext):
    """Обработка ввода количества грамм"""
    user_id = message.from_user.id
    
    try:
        grams = float(message.text.replace(",", "."))
        if grams <= 0:
            await message.answer("Количество должно быть положительным числом:")
            return
        
        data = await state.get_data()
        calories = (data["calories_per_100g"] * grams) / 100
        
        users[user_id]["logged_calories"] += calories
        
        logger.info(f"Пользователь {user_id} записал еду: {data['food_name']} - {calories:.1f} ккал")
        
        await state.clear()
        await message.answer(
            f"Записано: {data['food_name']} — {calories:.1f} ккал ({grams} г).\n\n"
            f"Всего потреблено сегодня: {users[user_id]['logged_calories']:.1f} ккал"
        )
    except ValueError:
        await message.answer("Пожалуйста, введите число:")


@router.message(Command("log_workout"))
async def cmd_log_workout(message: Message):
    """Логирование тренировки"""
    user_id = message.from_user.id
    init_user(user_id)
    reset_daily_stats(user_id)
    
    args = message.text.split()
    if len(args) < 3:
        await message.answer(
            "Укажите тип тренировки и время.\n"
            "Пример: /log_workout бег 30\n\n"
            "Доступные типы: бег, ходьба, плавание, велосипед, кардио"
        )
        return
    
    workout_type = args[1].lower()
    
    try:
        duration = int(args[2])
        if duration <= 0:
            await message.answer("Время тренировки должно быть положительным числом.")
            return
        
        calories_burned = get_workout_calories(workout_type, duration)
        
        users[user_id]["burned_calories"] += calories_burned
        
        extra_water = (duration // 30) * 200
        if extra_water == 0 and duration > 0:
            extra_water = 200
        
        logger.info(f"Пользователь {user_id} записал тренировку: {workout_type} {duration} мин - {calories_burned} ккал")
        
        await message.answer(
            f"{workout_type.capitalize()} {duration} минут — {calories_burned} ккал сожжено.\n\n"
            f"Рекомендация: выпейте дополнительно {extra_water} мл воды.\n\n"
            f"Всего сожжено сегодня: {users[user_id]['burned_calories']} ккал"
        )
    except ValueError:
        await message.answer("Укажите корректное время в минутах.\nПример: /log_workout бег 30")


# ============== Проверка прогресса ==============

@router.message(Command("check_progress"))
async def cmd_check_progress(message: Message):
    """Показывает текущий прогресс"""
    user_id = message.from_user.id
    user = init_user(user_id)
    reset_daily_stats(user_id)
    
    logger.info(f"Пользователь {user_id} запросил прогресс")
    
    if user["weight"] is None:
        await message.answer(
            "Профиль не настроен!\n"
            "Используйте /set_profile для настройки."
        )
        return
    
    water_logged = user["logged_water"]
    water_goal = user["water_goal"]
    water_remaining = max(0, water_goal - water_logged)
    water_percent = min(100, int((water_logged / water_goal) * 100))
    
    calories_logged = user["logged_calories"]
    calories_goal = user["calorie_goal"]
    calories_burned = user["burned_calories"]
    calories_balance = calories_logged - calories_burned
    calories_remaining = max(0, calories_goal - calories_balance)
    calorie_percent = min(100, int((calories_balance / calories_goal) * 100)) if calories_goal > 0 else 0
    
    water_bar = "█" * (water_percent // 10) + "░" * (10 - water_percent // 10)
    calorie_bar = "█" * (calorie_percent // 10) + "░" * (10 - calorie_percent // 10)
    
    await message.answer(
        f"Ваш прогресс на сегодня:\n\n"
        f"**Вода:**\n"
        f"[{water_bar}] {water_percent}%\n"
        f"• Выпито: {water_logged} мл из {water_goal} мл\n"
        f"• Осталось: {water_remaining} мл\n\n"
        f"**Калории:**\n"
        f"[{calorie_bar}] {calorie_percent}%\n"
        f"• Потреблено: {calories_logged:.0f} ккал из {calories_goal} ккал\n"
        f"• Сожжено: {calories_burned} ккал\n"
        f"• Баланс: {calories_balance:.0f} ккал\n"
        f"• До цели: {calories_remaining:.0f} ккал",
        parse_mode="Markdown"
    )


dp.include_router(router)


async def main():
    """Запуск бота"""
    logger.info("Бот запущен")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
