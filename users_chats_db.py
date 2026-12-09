import os
import motor.motor_asyncio

DATABASE_URI = os.environ.get("DATABASE_URI", "")
DATABASE_NAME = os.environ.get("DATABASE_NAME", "AnujithBotDB")


class Database:
    def __init__(self, uri, database_name):
        self._client = motor.motor_asyncio.AsyncIOMotorClient(uri)
        self.db = self._client[database_name]
        self.col = self.db.users

    def new_user(self, user_id, name):
        return {
            "id": int(user_id),
            "name": name or "",
        }

    async def add_user(self, user_id, name=""):
        if not await self.is_user_exist(user_id):
            await self.col.insert_one(self.new_user(user_id, name))

    async def is_user_exist(self, user_id):
        user = await self.col.find_one({"id": int(user_id)})
        return bool(user)

    async def total_users_count(self):
        return await self.col.count_documents({})

    async def get_all_users(self):
        return self.col.find({})

    async def delete_user(self, user_id):
        await self.col.delete_many({"id": int(user_id)})


db = Database(DATABASE_URI, DATABASE_NAME)
