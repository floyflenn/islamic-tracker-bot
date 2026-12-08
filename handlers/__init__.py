from aiogram import Router
from . import common, prayers, tasks, groups

def setup_routers():
    router = Router()
    router.include_router(common.router)
    router.include_router(prayers.router)
    router.include_router(tasks.router)
    router.include_router(groups.router)
    return router
