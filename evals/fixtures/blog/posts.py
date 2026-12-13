class Post:
    def __init__(self, title, body=""):
        self.title = title
        self.body = body

    def word_count(self):
        return len(self.body.split())
