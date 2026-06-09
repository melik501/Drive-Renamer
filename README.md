# Google Drive AI File Renamer

This Python script automates the process of organizing and renaming unclassified files (images and PDFs) in a Google Drive folder. It uses the **Gemini 3.1 Flash Lite API** to analyze the content of documents and generates descriptive filenames.

## Features
* **AI-Powered Analysis:** Reads PDFs and images using Gemini API.
* **Auto-Categorization:** Sorts files into specific folders like `[MCQ]`, `[Lecture]`, `[Written_Exam]`.
* **Smart Retry Logic:** Automatically handles Google API rate limits with dynamic exponential backoff.
* **Corrupted File Handling:** Isolates unreadable files into a separate `Corrupted` folder.