//+------------------------------------------------------------------+
//| ChanMt5Common.mqh                                                |
//| Shared helpers for Chan MT5 indicators/EAs.                      |
//+------------------------------------------------------------------+
#ifndef CHAN_MT5_COMMON_MQH
#define CHAN_MT5_COMMON_MQH

string ChanTrim(string s)
{
   int start = 0;
   int end = StringLen(s) - 1;
   while(start <= end && StringGetCharacter(s, start) <= 32) start++;
   while(end >= start && StringGetCharacter(s, end) <= 32) end--;
   if(start > end) return "";
   return StringSubstr(s, start, end - start + 1);
}

string ChanNormalizeJsonText(string text)
{
   string clean = "";
   for(int i = 0; i < StringLen(text); i++)
   {
      int ch = StringGetCharacter(text, i);
      if(ch >= 32)
         clean += StringSubstr(text, i, 1);
   }
   return clean;
}

bool ChanReadFileText(string fileName, string &text)
{
   text = "";

   // The binary one-shot read avoids repeated string concatenation on large
   // JSON files. Fall back to text records on terminals where the binary read
   // returns an incomplete/non-searchable string.
   int handle = FileOpen(fileName, FILE_READ | FILE_BIN | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle != INVALID_HANDLE)
   {
      int fileSize = (int)FileSize(handle);
      if(fileSize > 0)
         text = FileReadString(handle, fileSize);
      FileClose(handle);
      if(StringFind(text, "{") >= 0 && StringFind(text, ":") >= 0)
         return true;
   }

   handle = FileOpen(fileName, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle == INVALID_HANDLE)
      return false;

   text = "";
   while(!FileIsEnding(handle))
      text += FileReadString(handle);
   FileClose(handle);
   text = ChanNormalizeJsonText(text);
   return (StringLen(text) > 0);
}

bool ChanReadFilePrefix(string fileName, int maxBytes, string &text)
{
   text = "";
   int bytesToRead = MathMax(256, maxBytes);
   int handle = FileOpen(fileName, FILE_READ | FILE_BIN | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle != INVALID_HANDLE)
   {
      int fileSize = (int)FileSize(handle);
      if(fileSize > 0)
         text = FileReadString(handle, MathMin(fileSize, bytesToRead));
      FileClose(handle);
      if(StringLen(text) > 0)
         return true;
   }

   handle = FileOpen(fileName, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(handle == INVALID_HANDLE)
      return false;
   while(!FileIsEnding(handle) && StringLen(text) < bytesToRead)
      text += FileReadString(handle);
   FileClose(handle);
   return StringLen(text) > 0;
}

string ChanGetJsonValue(string obj, string key)
{
   string keypat = "\"" + key + "\"";
   int kpos = StringFind(obj, keypat);
   if(kpos < 0) return "";
   int colon = StringFind(obj, ":", kpos + StringLen(keypat));
   if(colon < 0) return "";
   int i = colon + 1;
   while(i < StringLen(obj))
   {
      int ch = StringGetCharacter(obj, i);
      if(ch != 32 && ch != 9 && ch != 10 && ch != 13) break;
      i++;
   }
   if(i >= StringLen(obj)) return "";

   int ch = StringGetCharacter(obj, i);
   if(ch == 34)
   {
      int endq = StringFind(obj, "\"", i + 1);
      if(endq < 0) return "";
      return StringSubstr(obj, i + 1, endq - (i + 1));
   }

   int comma = StringFind(obj, ",", i);
   int brace = StringFind(obj, "}", i);
   int bracket = StringFind(obj, "]", i);
   int endpos = StringLen(obj);
   if(comma >= 0 && comma < endpos) endpos = comma;
   if(brace >= 0 && brace < endpos) endpos = brace;
   if(bracket >= 0 && bracket < endpos) endpos = bracket;
   return ChanTrim(StringSubstr(obj, i, endpos - i));
}

bool ChanJsonBoolValue(string obj, string key, bool defaultValue)
{
   string value = ChanTrim(ChanGetJsonValue(obj, key));
   if(value == "") return defaultValue;
   if(value == "true" || value == "1" || value == "True" || value == "TRUE") return true;
   if(value == "false" || value == "0" || value == "False" || value == "FALSE") return false;
   return defaultValue;
}

int ChanFindMatchingJsonChar(string text, int openPos, int openChar, int closeChar)
{
   int depth = 0;
   bool inString = false;
   bool escaped = false;
   for(int i = openPos; i < StringLen(text); i++)
   {
      int ch = StringGetCharacter(text, i);
      if(inString)
      {
         if(escaped) { escaped = false; continue; }
         if(ch == 92) { escaped = true; continue; }
         if(ch == 34) inString = false;
         continue;
      }
      if(ch == 34) { inString = true; continue; }
      if(ch == openChar) depth++;
      if(ch == closeChar)
      {
         depth--;
         if(depth == 0) return i;
      }
   }
   return -1;
}

string ChanExtractJsonArrayByKey(string json, string key)
{
   string keypat = "\"" + key + "\"";
   int kpos = StringFind(json, keypat);
   if(kpos < 0) return "";
   int bpos = StringFind(json, "[", kpos + StringLen(keypat));
   if(bpos < 0) return "";
   int epos = ChanFindMatchingJsonChar(json, bpos, 91, 93);
   if(epos < 0) return "";
   return StringSubstr(json, bpos + 1, epos - bpos - 1);
}

int ChanSimpleTextChecksum(string text)
{
   int checksum = 0;
   for(int i = 0; i < StringLen(text); i++)
      checksum = (checksum * 131 + StringGetCharacter(text, i)) & 0x7fffffff;
   return checksum;
}

string ChanSafeFileToken(string s)
{
   string text = ChanTrim(s);
   string chars[] = {" ", "'", "/", "\\", ":", "."};
   for(int i = 0; i < ArraySize(chars); i++)
      StringReplace(text, chars[i], "_");
   return text;
}

string ChanResolveLevelToken()
{
   ENUM_TIMEFRAMES tf = (ENUM_TIMEFRAMES)Period();
   if(tf == PERIOD_M1)  return "KL_TYPE_K_1M";
   if(tf == PERIOD_M5)  return "KL_TYPE_K_5M";
   if(tf == PERIOD_M15) return "KL_TYPE_K_15M";
   if(tf == PERIOD_M30) return "KL_TYPE_K_30M";
   if(tf == PERIOD_H1)  return "KL_TYPE_K_60M";
   if(tf == PERIOD_H4)  return "KL_TYPE_K_4H";
   if(tf == PERIOD_D1)  return "KL_TYPE_K_DAY";
   return "KL_TYPE_K_1M";
}

string ChanResolveTemplateFileName(string templateText)
{
   string resolved = ChanTrim(templateText);
   string safeSymbol = ChanSafeFileToken(_Symbol);
   string levelToken = ChanResolveLevelToken();
   StringReplace(resolved, "{SYMBOL}", safeSymbol);
   StringReplace(resolved, "{LEVEL}", levelToken);
   StringReplace(resolved, "{SIGNAL_LEVEL}", levelToken);
   StringReplace(resolved, "{PERIOD}", levelToken);
   return resolved;
}

string ChanResolveFallbackJsonFileName(string fileName)
{
   string resolved = ChanTrim(fileName);
   if(FileIsExist(resolved)) return resolved;

   string alt = resolved;
   if(StringFind(alt, "_combined_full.json") >= 0)
   {
      StringReplace(alt, "_combined_full.json", "_L1_full.json");
      if(FileIsExist(alt)) return alt;
   }
   alt = resolved;
   if(StringFind(alt, "_L1_full.json") >= 0)
   {
      StringReplace(alt, "_L1_full.json", "_combined_full.json");
      if(FileIsExist(alt)) return alt;
   }
   alt = resolved;
   if(StringFind(alt, "_combined.json") >= 0)
   {
      StringReplace(alt, "_combined.json", "_L1.json");
      if(FileIsExist(alt)) return alt;
   }
   alt = resolved;
   if(StringFind(alt, "_L1.json") >= 0)
   {
      StringReplace(alt, "_L1.json", "_combined.json");
      if(FileIsExist(alt)) return alt;
   }
   return resolved;
}

datetime ChanParseDateTime(string timeStr)
{
   timeStr = ChanTrim(ChanNormalizeJsonText(timeStr));
   StringReplace(timeStr, "T", " ");
   StringReplace(timeStr, "Z", "");
   StringReplace(timeStr, ".", "-");
   StringReplace(timeStr, "/", "-");

   string datePart = "";
   string timePart = "00:00:00";
   int spacePos = StringFind(timeStr, " ");
   if(spacePos >= 0)
   {
      datePart = StringSubstr(timeStr, 0, spacePos);
      timePart = StringSubstr(timeStr, spacePos + 1);
   }
   else
      datePart = timeStr;

   string timeParts[];
   if(StringSplit(timePart, ':', timeParts) == 2)
      timePart += ":00";

   string dateParts[];
   if(StringSplit(datePart, '-', dateParts) == 3)
   {
      if(StringLen(dateParts[1]) == 1) dateParts[1] = "0" + dateParts[1];
      if(StringLen(dateParts[2]) == 1) dateParts[2] = "0" + dateParts[2];
      return StringToTime(dateParts[0] + "." + dateParts[1] + "." + dateParts[2] + " " + timePart);
   }
   return 0;
}

void ChanDeleteObjectsByPrefix(string prefix)
{
   if(StringLen(prefix) == 0) return;
   int total = ObjectsTotal(0);
   for(int i = total - 1; i >= 0; i--)
   {
      string name = ObjectName(0, i);
      if(StringLen(name) >= StringLen(prefix) && StringFind(name, prefix) == 0)
         ObjectDelete(0, name);
   }
}

bool ChanSamePrice(double left, double right)
{
   return MathAbs(left - right) < _Point * 0.5;
}

datetime ChanGetObjectPointTime(string objName, int pointIndex)
{
   return (datetime)ObjectGetInteger(0, objName, OBJPROP_TIME, pointIndex);
}

double ChanGetObjectPointPrice(string objName, int pointIndex)
{
   return ObjectGetDouble(0, objName, OBJPROP_PRICE, pointIndex);
}

void ChanSetObjectPoint(string objName, int pointIndex, datetime pointTime, double pointPrice)
{
   ObjectSetInteger(0, objName, OBJPROP_TIME, pointIndex, pointTime);
   ObjectSetDouble(0, objName, OBJPROP_PRICE, pointIndex, pointPrice);
}

string ChanBuildMetaObjectName(string owner, string prefix, string slotName)
{
   return "__" + owner + "_META__" + slotName + "__" + prefix;
}

void ChanWriteSlotMeta(string metaName, string fingerprint, string revision, int objectCount)
{
   if(ObjectFind(0, metaName) < 0)
   {
      if(!ObjectCreate(0, metaName, OBJ_LABEL, 0, 0, 0))
         return;
      ObjectSetInteger(0, metaName, OBJPROP_CORNER, CORNER_LEFT_UPPER);
      ObjectSetInteger(0, metaName, OBJPROP_XDISTANCE, 0);
      ObjectSetInteger(0, metaName, OBJPROP_YDISTANCE, 0);
   }
   ObjectSetString(0, metaName, OBJPROP_TEXT, fingerprint + "\n" + revision + "\n" + IntegerToString(objectCount));
   ObjectSetInteger(0, metaName, OBJPROP_HIDDEN, true);
   ObjectSetInteger(0, metaName, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, metaName, OBJPROP_SELECTED, false);
   ObjectSetInteger(0, metaName, OBJPROP_COLOR, clrNONE);
}

bool ChanTryReadSlotMeta(string metaName, string &fingerprint, string &revision, int &objectCount)
{
   if(ObjectFind(0, metaName) < 0) return false;
   string text = ObjectGetString(0, metaName, OBJPROP_TEXT);
   if(StringLen(text) == 0) return false;
   string parts[];
   int count = StringSplit(text, '\n', parts);
   if(count < 3) return false;
   fingerprint = parts[0];
   revision = parts[1];
   objectCount = (int)StringToInteger(parts[2]);
   return true;
}

bool ChanSlotObjectsExist(string prefix, int expectedCount, string suffixPrefix = "")
{
   if(expectedCount <= 0) return true;
   for(int i = 0; i < expectedCount; i++)
   {
      string name = prefix + suffixPrefix + IntegerToString(i);
      if(ObjectFind(0, name) < 0) return false;
   }
   return true;
}

#endif
