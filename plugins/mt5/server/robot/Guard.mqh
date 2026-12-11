//+------------------------------------------------------------------+
//| ClaudeMT5/Guard.mqh - the safety layer of the mt5 Claude Code    |
//| plugin's robots. Every robot trades ONLY through the Claude*     |
//| functions below; the plugin refuses to compile one that calls    |
//| OrderSend or CTrade itself.                                      |
//|                                                                  |
//| The limits come from the plugin's settings and the strategy's    |
//| own limits, written as #define CLAUDE_... by compile_robot just  |
//| before this file is included. The same rules as the plugin's     |
//| server: the strategy's magic number on every order, its symbols  |
//| only, max lots, a stop loss, open positions, trades a day, daily |
//| loss, risk per trade, live accounts, the emergency stop, and     |
//| "finishing" (no new trades, manage the open ones).               |
//+------------------------------------------------------------------+
#ifndef CLAUDE_MT5_GUARD
#define CLAUDE_MT5_GUARD

#ifndef CLAUDE_MAGIC
#error "Compile robots through the mt5 plugin (compile_robot): it sets the limits."
#endif

#include <Trade/Trade.mqh>

#define CLAUDE_MAGIC_MANUAL 26120401
#define CLAUDE_MAGIC_FIRST  26121001
#define CLAUDE_MAGIC_LAST   26130999

CTrade ClaudeTrade_;
string ClaudeLastRefusal = "";   // why the last Claude* call refused, "" if it did not

//--- helpers ---------------------------------------------------------

bool ClaudeRefuse_(string code, string why)
  {
   ClaudeLastRefusal = code + ": " + why;
   PrintFormat("ClaudeMT5 REFUSED %s: %s", code, why);
   return false;
  }

bool ClaudeIsPluginMagic(long magic)
  {
   return magic == CLAUDE_MAGIC_MANUAL || (magic >= CLAUDE_MAGIC_FIRST && magic <= CLAUDE_MAGIC_LAST);
  }

bool ClaudeSymbolAllowed(string symbol)
  {
   string list[];
   int n = StringSplit(CLAUDE_SYMBOLS, ',', list);
   for(int i = 0; i < n; i++)
      if(list[i] == symbol)
         return true;
   return false;
  }

// The emergency stop (mt5 stop) and the strategy's "finishing" status, as files in MT5's
// common folder written by the plugin. Ignored in the Strategy Tester.
bool ClaudeStopped()
  {
   if(MQLInfoInteger(MQL_TESTER))
      return false;
   return FileIsExist("ClaudeMT5\\STOP", FILE_COMMON);
  }

bool ClaudeFinishing()
  {
   if(MQLInfoInteger(MQL_TESTER))
      return false;
   return FileIsExist("ClaudeMT5\\" + CLAUDE_STRATEGY + ".finishing", FILE_COMMON);
  }

// This robot's open positions (or pending orders), optionally on one symbol: fills tickets, returns the count.
int ClaudeOwnPositions(ulong &tickets[], string symbol = "")
  {
   ArrayResize(tickets, 0);
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong t = PositionGetTicket(i);
      if(t == 0 || PositionGetInteger(POSITION_MAGIC) != CLAUDE_MAGIC)
         continue;
      if(symbol != "" && PositionGetString(POSITION_SYMBOL) != symbol)
         continue;
      int n = ArraySize(tickets);
      ArrayResize(tickets, n + 1);
      tickets[n] = t;
     }
   return ArraySize(tickets);
  }

int ClaudeOwnOrders(ulong &tickets[], string symbol = "")
  {
   ArrayResize(tickets, 0);
   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong t = OrderGetTicket(i);
      if(t == 0 || OrderGetInteger(ORDER_MAGIC) != CLAUDE_MAGIC)
         continue;
      if(symbol != "" && OrderGetString(ORDER_SYMBOL) != symbol)
         continue;
      int n = ArraySize(tickets);
      ArrayResize(tickets, n + 1);
      tickets[n] = t;
     }
   return ArraySize(tickets);
  }

int ClaudePositionsCount(string symbol = "")
  {
   ulong t[];
   return ClaudeOwnPositions(t, symbol);
  }

// A finishing robot whose trades are all closed says so with a file in MT5's common folder: the
// plugin's runner then marks the strategy paused (or retired) and takes it out of MT5. Checked at
// most once a minute, from ClaudeNewBar and ClaudeCanOpen.
void ClaudeReportFinished_()
  {
   static datetime checked = 0;
   if(MQLInfoInteger(MQL_TESTER) || TimeLocal() - checked < 60)
      return;
   checked = TimeLocal();
   if(!ClaudeFinishing())
      return;
   ulong p[], o[];
   if(ClaudeOwnPositions(p) > 0 || ClaudeOwnOrders(o) > 0)
      return;
   string name = "ClaudeMT5\\" + CLAUDE_STRATEGY + ".finished";
   if(FileIsExist(name, FILE_COMMON))
      return;
   int h = FileOpen(name, FILE_WRITE | FILE_TXT | FILE_COMMON);
   if(h != INVALID_HANDLE)
     {
      FileWriteString(h, "finished\n");
      FileClose(h);
      Print("ClaudeMT5 FINISHED: no open trades left; the plugin takes this robot out of MT5.");
     }
  }

// Orders opened in the last 24 hours: this robot's (own = true) or all of the plugin's.
int ClaudeOrdersLastDay_(bool own)
  {
   datetime since = TimeCurrent() - 86400;
   int count = 0;
   if(HistorySelect(since, TimeCurrent() + 60))
      for(int i = HistoryOrdersTotal() - 1; i >= 0; i--)
        {
         ulong t = HistoryOrderGetTicket(i);
         long magic = HistoryOrderGetInteger(t, ORDER_MAGIC);
         ENUM_ORDER_TYPE type = (ENUM_ORDER_TYPE)HistoryOrderGetInteger(t, ORDER_TYPE);
         bool opening = HistoryOrderGetInteger(t, ORDER_POSITION_ID) == 0 || HistoryOrderGetInteger(t, ORDER_POSITION_ID) == (long)t;
         if(!opening || type > ORDER_TYPE_SELL_STOP_LIMIT)
            continue;
         if((own && magic == CLAUDE_MAGIC) || (!own && ClaudeIsPluginMagic(magic)))
            count++;
        }
   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong t = OrderGetTicket(i);
      long magic = OrderGetInteger(ORDER_MAGIC);
      if((datetime)OrderGetInteger(ORDER_TIME_SETUP) >= since && ((own && magic == CLAUDE_MAGIC) || (!own && ClaudeIsPluginMagic(magic))))
         count++;
     }
   return count;
  }

// Today's result (broker day): closed trades since midnight plus open positions' floating profit.
double ClaudeDayResult_(double &start_balance)
  {
   datetime midnight = TimeCurrent() - TimeCurrent() % 86400;
   double realized = 0;
   if(HistorySelect(midnight, TimeCurrent() + 60))
      for(int i = HistoryDealsTotal() - 1; i >= 0; i--)
        {
         ulong t = HistoryDealGetTicket(i);
         long type = HistoryDealGetInteger(t, DEAL_TYPE);
         if(type != DEAL_TYPE_BUY && type != DEAL_TYPE_SELL)
            continue;
         realized += HistoryDealGetDouble(t, DEAL_PROFIT) + HistoryDealGetDouble(t, DEAL_COMMISSION)
                     + HistoryDealGetDouble(t, DEAL_SWAP) + HistoryDealGetDouble(t, DEAL_FEE);
        }
   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   start_balance = balance - realized;
   return realized + AccountInfoDouble(ACCOUNT_EQUITY) - balance;
  }

// Whether anything new may be opened now (stop, finishing, live account, positions, trades a day, daily loss).
bool ClaudeCanOpen()
  {
   ClaudeLastRefusal = "";
   ClaudeReportFinished_();
   if(ClaudeStopped())
      return ClaudeRefuse_("STOPPED", "the emergency stop is on (mt5 resume)");
   if(ClaudeFinishing())
      return ClaudeRefuse_("STRATEGY_NOT_ACTIVE", "the strategy is finishing: it only manages its open trades");
   if(AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_REAL && !CLAUDE_ALLOW_LIVE)
      return ClaudeRefuse_("LIVE_REFUSED", "a LIVE account, and allow_live is off");
   if(PositionsTotal() >= CLAUDE_MAX_ACCOUNT_POSITIONS)
      return ClaudeRefuse_("POSITION_LIMIT", StringFormat("%d positions are open (max_open_positions)", PositionsTotal()));
   if(CLAUDE_MAX_POSITIONS > 0 && ClaudePositionsCount() >= CLAUDE_MAX_POSITIONS)
      return ClaudeRefuse_("STRATEGY_POSITION_LIMIT", StringFormat("the strategy has %d open positions (max_positions)", CLAUDE_MAX_POSITIONS));
   if(ClaudeOrdersLastDay_(false) >= CLAUDE_MAX_ACCOUNT_ORDERS_PER_DAY)
      return ClaudeRefuse_("DAILY_LIMIT", "max_orders_per_day is reached");
   if(CLAUDE_MAX_TRADES_PER_DAY > 0 && ClaudeOrdersLastDay_(true) >= CLAUDE_MAX_TRADES_PER_DAY)
      return ClaudeRefuse_("STRATEGY_DAILY_LIMIT", "the strategy's max_trades_per_day is reached");
   double start = 0;
   double result = ClaudeDayResult_(start);
   if(start > 0 && -result >= start * CLAUDE_MAX_DAILY_LOSS_PCT / 100.0)
      return ClaudeRefuse_("DAILY_LOSS_LIMIT", StringFormat("today's result %.2f is past max_daily_loss_percent", result));
   return true;
  }

//--- opening -----------------------------------------------------------

bool ClaudeOpen_(ENUM_ORDER_TYPE type, string symbol, double volume, double price, double sl, double tp, datetime expiration, string comment)
  {
   if(!ClaudeCanOpen())
      return false;
   if(!ClaudeSymbolAllowed(symbol))
      return ClaudeRefuse_("SYMBOL_NOT_IN_STRATEGY", symbol + " is not one of the strategy's symbols (" + CLAUDE_SYMBOLS + ")");
   if(!SymbolSelect(symbol, true))
      return ClaudeRefuse_("UNKNOWN_SYMBOL", symbol);
   double step = SymbolInfoDouble(symbol, SYMBOL_VOLUME_STEP);
   double vmin = SymbolInfoDouble(symbol, SYMBOL_VOLUME_MIN);
   if(step > 0)
      volume = MathFloor(volume / step + 1e-9) * step;
   volume = NormalizeDouble(volume, 8);
   if(volume < vmin)
      return ClaudeRefuse_("INVALID_VOLUME", StringFormat("%.2f lots is under the symbol's minimum %.2f", volume, vmin));
   if(volume > CLAUDE_MAX_VOLUME + 1e-9)
      return ClaudeRefuse_("VOLUME_LIMIT", StringFormat("%.2f lots is over max_volume %.2f", volume, CLAUDE_MAX_VOLUME));
   bool buy = (type == ORDER_TYPE_BUY || type == ORDER_TYPE_BUY_LIMIT || type == ORDER_TYPE_BUY_STOP);
   bool market = (type == ORDER_TYPE_BUY || type == ORDER_TYPE_SELL);
   double entry = market ? (buy ? SymbolInfoDouble(symbol, SYMBOL_ASK) : SymbolInfoDouble(symbol, SYMBOL_BID)) : price;
   if(entry <= 0)
      return ClaudeRefuse_("NO_PRICE", "no price for " + symbol);
   if(sl <= 0 && CLAUDE_REQUIRE_SL)
      return ClaudeRefuse_("STOP_LOSS_REQUIRED", "every order needs a stop loss (require_stop_loss)");
   if(sl > 0 && ((buy && sl >= entry) || (!buy && sl <= entry)))
      return ClaudeRefuse_("INVALID_STOPS", "the stop loss is on the wrong side of the entry");
   if(tp > 0 && ((buy && tp <= entry) || (!buy && tp >= entry)))
      return ClaudeRefuse_("INVALID_STOPS", "the take profit is on the wrong side of the entry");
   if(sl > 0 && CLAUDE_RISK_PCT > 0)
     {
      double profit = 0;
      if(OrderCalcProfit(buy ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, symbol, volume, entry, sl, profit)
         && -profit > AccountInfoDouble(ACCOUNT_BALANCE) * CLAUDE_RISK_PCT / 100.0)
         return ClaudeRefuse_("STRATEGY_RISK_LIMIT", StringFormat("it risks %.2f at its stop loss, over risk_percent %.2f%%", -profit, CLAUDE_RISK_PCT));
     }
   int digits = (int)SymbolInfoInteger(symbol, SYMBOL_DIGITS);
   sl = sl > 0 ? NormalizeDouble(sl, digits) : 0;
   tp = tp > 0 ? NormalizeDouble(tp, digits) : 0;
   price = NormalizeDouble(price, digits);
   ClaudeTrade_.SetExpertMagicNumber(CLAUDE_MAGIC);
   ClaudeTrade_.SetDeviationInPoints(20);
   ClaudeTrade_.SetTypeFillingBySymbol(symbol);
   string note = StringSubstr(comment == "" ? CLAUDE_STRATEGY : comment, 0, 31);
   ENUM_ORDER_TYPE_TIME when = expiration > 0 ? ORDER_TIME_SPECIFIED : ORDER_TIME_GTC;
   bool sent = false;
   switch(type)
     {
      case ORDER_TYPE_BUY:        sent = ClaudeTrade_.Buy(volume, symbol, 0.0, sl, tp, note); break;
      case ORDER_TYPE_SELL:       sent = ClaudeTrade_.Sell(volume, symbol, 0.0, sl, tp, note); break;
      case ORDER_TYPE_BUY_LIMIT:  sent = ClaudeTrade_.BuyLimit(volume, price, symbol, sl, tp, when, expiration, note); break;
      case ORDER_TYPE_SELL_LIMIT: sent = ClaudeTrade_.SellLimit(volume, price, symbol, sl, tp, when, expiration, note); break;
      case ORDER_TYPE_BUY_STOP:   sent = ClaudeTrade_.BuyStop(volume, price, symbol, sl, tp, when, expiration, note); break;
      case ORDER_TYPE_SELL_STOP:  sent = ClaudeTrade_.SellStop(volume, price, symbol, sl, tp, when, expiration, note); break;
      default: return ClaudeRefuse_("INVALID_REQUEST", "unsupported order type");
     }
   uint code = ClaudeTrade_.ResultRetcode();
   if(!sent || (code != TRADE_RETCODE_DONE && code != TRADE_RETCODE_PLACED && code != TRADE_RETCODE_DONE_PARTIAL))
      return ClaudeRefuse_("ORDER_REJECTED", StringFormat("%u %s", code, ClaudeTrade_.ResultRetcodeDescription()));
   PrintFormat("ClaudeMT5 OPENED %s %s %.2f lots at %s, sl %s, tp %s", EnumToString(type), symbol, volume,
               DoubleToString(market ? ClaudeTrade_.ResultPrice() : price, digits), DoubleToString(sl, digits), DoubleToString(tp, digits));
   return true;
  }

// Market orders. sl and tp are prices (0 = none; a stop loss is required unless the user turned it off).
bool ClaudeBuy(string symbol, double volume, double sl, double tp = 0, string comment = "")
  { return ClaudeOpen_(ORDER_TYPE_BUY, symbol, volume, 0, sl, tp, 0, comment); }
bool ClaudeSell(string symbol, double volume, double sl, double tp = 0, string comment = "")
  { return ClaudeOpen_(ORDER_TYPE_SELL, symbol, volume, 0, sl, tp, 0, comment); }
// Pending orders at price; expiration 0 = until cancelled.
bool ClaudeBuyLimit(string symbol, double volume, double price, double sl, double tp = 0, datetime expiration = 0, string comment = "")
  { return ClaudeOpen_(ORDER_TYPE_BUY_LIMIT, symbol, volume, price, sl, tp, expiration, comment); }
bool ClaudeSellLimit(string symbol, double volume, double price, double sl, double tp = 0, datetime expiration = 0, string comment = "")
  { return ClaudeOpen_(ORDER_TYPE_SELL_LIMIT, symbol, volume, price, sl, tp, expiration, comment); }
bool ClaudeBuyStop(string symbol, double volume, double price, double sl, double tp = 0, datetime expiration = 0, string comment = "")
  { return ClaudeOpen_(ORDER_TYPE_BUY_STOP, symbol, volume, price, sl, tp, expiration, comment); }
bool ClaudeSellStop(string symbol, double volume, double price, double sl, double tp = 0, datetime expiration = 0, string comment = "")
  { return ClaudeOpen_(ORDER_TYPE_SELL_STOP, symbol, volume, price, sl, tp, expiration, comment); }

//--- managing its own trades (always allowed, even when stopped or finishing) ---

bool ClaudeClose(ulong ticket, double volume = 0)
  {
   if(!PositionSelectByTicket(ticket))
      return ClaudeRefuse_("POSITION_NOT_FOUND", StringFormat("%I64u", ticket));
   if(PositionGetInteger(POSITION_MAGIC) != CLAUDE_MAGIC)
      return ClaudeRefuse_("NOT_YOURS", StringFormat("position %I64u is not this strategy's", ticket));
   ClaudeTrade_.SetExpertMagicNumber(CLAUDE_MAGIC);
   ClaudeTrade_.SetTypeFillingBySymbol(PositionGetString(POSITION_SYMBOL));
   bool done = volume > 0 && volume < PositionGetDouble(POSITION_VOLUME) ? ClaudeTrade_.PositionClosePartial(ticket, volume) : ClaudeTrade_.PositionClose(ticket);
   if(done)
      PrintFormat("ClaudeMT5 CLOSED %I64u", ticket);
   return done ? true : ClaudeRefuse_("ORDER_REJECTED", ClaudeTrade_.ResultRetcodeDescription());
  }

bool ClaudeModify(ulong ticket, double sl, double tp)
  {
   if(!PositionSelectByTicket(ticket))
      return ClaudeRefuse_("POSITION_NOT_FOUND", StringFormat("%I64u", ticket));
   if(PositionGetInteger(POSITION_MAGIC) != CLAUDE_MAGIC)
      return ClaudeRefuse_("NOT_YOURS", StringFormat("position %I64u is not this strategy's", ticket));
   if(sl <= 0 && CLAUDE_REQUIRE_SL)
      return ClaudeRefuse_("STOP_LOSS_REQUIRED", "a stop loss cannot be removed (require_stop_loss)");
   int digits = (int)SymbolInfoInteger(PositionGetString(POSITION_SYMBOL), SYMBOL_DIGITS);
   ClaudeTrade_.SetExpertMagicNumber(CLAUDE_MAGIC);
   if(ClaudeTrade_.PositionModify(ticket, NormalizeDouble(sl, digits), NormalizeDouble(tp, digits)))
      return true;
   return ClaudeRefuse_("ORDER_REJECTED", ClaudeTrade_.ResultRetcodeDescription());
  }

bool ClaudeCancel(ulong ticket)
  {
   if(!OrderSelect(ticket))
      return ClaudeRefuse_("ORDER_NOT_FOUND", StringFormat("%I64u", ticket));
   if(OrderGetInteger(ORDER_MAGIC) != CLAUDE_MAGIC)
      return ClaudeRefuse_("NOT_YOURS", StringFormat("order %I64u is not this strategy's", ticket));
   ClaudeTrade_.SetExpertMagicNumber(CLAUDE_MAGIC);
   return ClaudeTrade_.OrderDelete(ticket) ? true : ClaudeRefuse_("ORDER_REJECTED", ClaudeTrade_.ResultRetcodeDescription());
  }

//--- timing --------------------------------------------------------------

// True once per new candle of symbol/timeframe: the moment to decide on the candle that just closed (shift 1).
bool ClaudeNewBar(string symbol, ENUM_TIMEFRAMES timeframe)
  {
   ClaudeReportFinished_();
   static string keys[];
   static datetime seen[];
   string key = symbol + "|" + IntegerToString(timeframe);
   datetime bar = iTime(symbol, timeframe, 0);
   if(bar == 0)
      return false;
   int n = ArraySize(keys);
   for(int i = 0; i < n; i++)
      if(keys[i] == key)
        {
         if(seen[i] == bar)
            return false;
         seen[i] = bar;
         return true;
        }
   ArrayResize(keys, n + 1);
   ArrayResize(seen, n + 1);
   keys[n] = key;
   seen[n] = bar;
   return true;
  }

#endif
