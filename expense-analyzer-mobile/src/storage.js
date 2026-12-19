import AsyncStorage from "@react-native-async-storage/async-storage";

const STORAGE_KEY = "@expense_analyzer/entries";

export async function loadEntries() {
  try {
    const raw = await AsyncStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch (error) {
    console.warn("Could not load saved expenses:", error);
    return [];
  }
}

export async function saveEntries(entries) {
  try {
    await AsyncStorage.setItem(STORAGE_KEY, JSON.stringify(entries));
    return true;
  } catch (error) {
    console.warn("Could not save expenses:", error);
    return false;
  }
}

export async function clearEntries() {
  try {
    await AsyncStorage.removeItem(STORAGE_KEY);
  } catch (error) {
    console.warn("Could not clear expense history:", error);
  }
}
