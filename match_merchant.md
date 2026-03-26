1. Get the first transaction and see if the cleaned description matched an entry from the `merchant_aliases` table.
2. If so, move on to the next transaction. If not, move on to step 3.
3. Get list of merchants from all uneque marchants in the `merchant_aliases` table.
4. Get `top_k = 5` best matches using fuzzy matching.
5. If exactly one match exists that is >.95 then that is likely the match, confirm with the user then update the transactions and merchant_alias tables.
5. If not, search the `transactions` table for each of the matches. Create a Merchant class object from all the transaction that match that merchant. Create `list` containing all the merchant objects for the top possible merchants. Assign the amount and date bosters to the possible merchant name if enough data exists for that merchant.
6. If exactly one merchant makes it to a value greater than >.95 with booster applied confirm with the user then update the transactions and merchant_alias tables.
7. If there is still not a good match, ask the user for the answer then update the transactions and merchant_alias tables.


use learn_merchant

TODO:
[x] Create a Transaction class
[x] Get transactions that are missing merchants and create a list of Transaction class objects `load_transaction_without_merchants -> list[Transaction]`.
[x] Match clean transation descriptions with merchant_aliases. `match_merchant_aliases -> tuple[int, int]`.
[x] Get a list of all the merchants. `merchant_name_list -> list[str]`.
[ ] Fuzzy match transactions output a list of top_k tuples.
    [ ] If there is only one match >94 then confirm with the user.
    [ ] If not, build Merchant objects for each of the merchants in the list. 
    [ ] If there are no matches at all then ask user for Merchant name.
    [ ] Add amount and date boostest to the scores. Check if there is one that floats to the top and is >94.
    [ ] If yes, confirm correctness with user.
    [ ] If not, ask for Merchant name from user.
